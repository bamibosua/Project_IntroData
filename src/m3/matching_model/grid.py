"""Full grid evaluation (models x V2 feature sets E1-E7) on the VALIDATION split only.

    python -m src.m3.matching_model.grid --strict

Loads `train` + `valid` once with the union of feature columns across all requested V2 feature sets,
evaluates every installed model on every feature set (reporting MRR@5, MRR@5_manual, Hit@1,
valid_logloss, and no-title stress MRR@5), frees memory aggressively between fits (`gc.collect()`
and `malloc_trim(0)` on Linux), and persists:

  - `<out-dir>/full_grid_model_x_fset.csv`
  - `<out-dir>/best_selection.json`
  - `<out-dir>/model_comparison.csv`             (slice at best feature set)
  - `<out-dir>/feature_ablation_<best_model>.csv` (slice at best model)

Downstream CLIs (`tuning.py`, `train.py`) can pass `--model auto`, `--feature-set auto`, and
`--params auto` to read these saved selections automatically without manual copy-paste.
"""

from __future__ import annotations

import argparse
import ctypes
import gc
import json
from pathlib import Path
import time

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from sklearn.metrics import log_loss

try:
    from src.m3.paths import DEFAULT_PATHS, PREDICTIONS_DIR, SPLITS_PATH
except ImportError:
    from m3.paths import DEFAULT_PATHS, PREDICTIONS_DIR, SPLITS_PATH

from .common import (
    FEATURE_SET_CHOICES,
    FEATURE_SET_METADATA,
    MODEL_NAMES,
    TOP_K,
    append_experiment_log,
    available_models,
    check_coverage,
    design_matrix,
    fit_on_partition,
    labeled,
    load_dataset,
    load_labels,
    load_splits,
    mrr_report,
    sorted_for_groups,
)
from .config import MAX_AUTO_TRAIN_PUBS

METRIC = f"MRR@{TOP_K}"
BEST_SELECTION_FILE = "best_selection.json"
FULL_GRID_FILE = "full_grid_model_x_fset.csv"

try:
    _LIBC = ctypes.CDLL("libc.so.6")

    def _malloc_trim() -> None:
        _LIBC.malloc_trim(0)
except OSError:
    def _malloc_trim() -> None:
        return None


def _sort_grid(grid: pd.DataFrame) -> pd.DataFrame:
    """Rank combinations: MRR@5 desc, MRR@5_manual desc, valid_logloss asc (NaN last),
    no_title_MRR@5 desc, n_features asc, fit_seconds asc."""
    ranked = grid.copy()
    if "valid_logloss" in ranked.columns:
        ranked["_ll"] = pd.to_numeric(ranked["valid_logloss"], errors="coerce").fillna(np.inf)
    else:
        ranked["_ll"] = np.inf
    sort_cols: list[str] = []
    ascending: list[bool] = []
    for col, asc in (
        (METRIC, False),
        (f"{METRIC}_manual", False),
        ("_ll", True),
        (f"no_title_{METRIC}", False),
        ("n_features", True),
        ("fit_seconds", True),
    ):
        if col in ranked.columns:
            sort_cols.append(col)
            ascending.append(asc)
    return (
        ranked.sort_values(sort_cols, ascending=ascending, na_position="last")
        .drop(columns="_ll")
        .reset_index(drop=True)
    )


def load_best_selection(tuning_dir: str | Path = PREDICTIONS_DIR / "tuning") -> tuple[str, str]:
    """Load `(best_model, best_fset)` from `best_selection.json` (or derive from `full_grid_model_x_fset.csv`)."""
    base = Path(tuning_dir)
    sel_path = base / BEST_SELECTION_FILE
    if sel_path.is_file():
        data = json.loads(sel_path.read_text(encoding="utf-8"))
        model = str(data.get("best_model", "")).strip()
        fset = str(data.get("best_fset", "")).strip()
        if model not in MODEL_NAMES:
            raise ValueError(f"Invalid best_model '{model}' in {sel_path}. Expected one of {list(MODEL_NAMES)}")
        if fset not in FEATURE_SET_CHOICES:
            raise ValueError(f"Invalid best_fset '{fset}' in {sel_path}. Expected one of {list(FEATURE_SET_CHOICES)}")
        return model, fset

    grid_path = base / FULL_GRID_FILE
    if grid_path.is_file():
        grid = _sort_grid(pd.read_csv(grid_path))
        if not grid.empty:
            model = str(grid.loc[0, "model"]).strip()
            fset = str(grid.loc[0, "feature_set"]).strip()
            if model in MODEL_NAMES and fset in FEATURE_SET_CHOICES:
                return model, fset

    raise FileNotFoundError(
        f"Cannot resolve 'auto' selection: neither {sel_path} nor {grid_path} exists. "
        "Run 'python -m src.m3.matching_model.grid --strict' first, or pass explicit --model / --feature-set."
    )


def load_best_params(model: str, tuning_dir: str | Path = PREDICTIONS_DIR / "tuning") -> dict:
    """Load tuned hyperparameters for `model` from `<tuning_dir>/best_params_<model>.json`."""
    path = Path(tuning_dir) / f"best_params_{model}.json"
    if not path.is_file():
        raise FileNotFoundError(
            f"Cannot resolve '--params auto': {path} does not exist. "
            f"Run 'python -m src.m3.matching_model.tuning tune --model {model} ...' first, "
            "or pass explicit --params '{...}'."
        )
    data = json.loads(path.read_text(encoding="utf-8"))
    params = data.get("best", {}).get("params") if isinstance(data, dict) else None
    if not isinstance(params, dict):
        raise ValueError(f"Unexpected format in {path}: expected JSON object at best.params")
    return params


def _read_feature_sets_metadata(features_path: str | Path) -> dict[str, list[str]]:
    path = Path(features_path)
    if path.is_dir():
        candidates = [
            path / "features" / "valid_features.parquet",
            path / "valid_features.parquet",
        ]
        table_path = next((p for p in candidates if p.is_file()), None)
        if table_path is None:
            raise FileNotFoundError(f"Cannot find valid_features.parquet inside {path}")
    else:
        table_path = path
    schema = pq.read_schema(table_path)
    raw = (schema.metadata or {}).get(FEATURE_SET_METADATA)
    if raw is None:
        raise ValueError(f"Parquet file {table_path} does not contain V2 '{FEATURE_SET_METADATA.decode()}' metadata")
    return json.loads(raw)


def run_grid(
    features_path,
    splits_path,
    out_dir: str | Path = PREDICTIONS_DIR / "tuning",
    seed: int = 42,
    labels_path=None,
    max_auto_train: int | None = MAX_AUTO_TRAIN_PUBS,
    strict: bool = False,
    models: list[str] | None = None,
    feature_sets: list[str] | None = None,
    resume: bool = False,
) -> pd.DataFrame:
    """Evaluate all `(feature_set, model)` combinations on `valid` and persist selection artifacts."""
    from .experiments import _mask_dataframe

    fsets_meta = _read_feature_sets_metadata(features_path)
    if feature_sets:
        unknown_sets = [s for s in feature_sets if s not in fsets_meta]
        if unknown_sets:
            raise ValueError(f"Unknown feature set(s) {unknown_sets}. Available: {sorted(fsets_meta)}")
        chosen_sets = feature_sets
    else:
        chosen_sets = [s for s in FEATURE_SET_CHOICES if s in fsets_meta]
    if not chosen_sets:
        raise ValueError(f"No V2 feature sets found in {features_path}")

    if models:
        unknown_models = [m for m in models if m not in MODEL_NAMES]
        if unknown_models:
            raise ValueError(f"Unknown model(s) {unknown_models}. Choose from {list(MODEL_NAMES)}")
        chosen_models = models
    else:
        chosen_models = available_models()

    all_cols = list(dict.fromkeys(c for s in chosen_sets for c in fsets_meta[s]))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    out_csv = out / FULL_GRID_FILE

    rows: list[dict] = pd.read_csv(out_csv).to_dict(orient="records") if (resume and out_csv.is_file()) else []
    done = {(str(r["feature_set"]), str(r["model"])) for r in rows}
    total = len(chosen_sets) * len(chosen_models)
    if resume and done:
        print(f"[GRID] Resuming with {len(done)}/{total} completed cells from {out_csv}", flush=True)

    if any((s, m) not in done for s in chosen_sets for m in chosen_models):
        splits = load_splits(splits_path)
        labels = load_labels(labels_path) if labels_path else None
        df = load_dataset(
            features_path, splits_path, labels_path, ("train", "valid"),
            max_auto_train, seed, required_features=all_cols,
        )
        expected_valid = check_coverage(df, splits, labels, "valid", strict=strict, features_path=features_path)
        valid = sorted_for_groups(labeled(df[df["partition"] == "valid"]))
        valid_no_title = _mask_dataframe(valid, "5_no_title")

        idx = len(done)
        for fset in chosen_sets:
            cols = [c for c in fsets_meta[fset] if c in df.columns]
            for model in chosen_models:
                if (fset, model) in done:
                    continue
                idx += 1
                t0 = time.perf_counter()
                scorer = fit_on_partition(df, model, None, cols, "train", seed)
                fit_seconds = round(time.perf_counter() - t0, 2)

                scores = scorer.score(design_matrix(valid, cols))
                report = mrr_report(valid, scores, expected_entries=expected_valid)
                ll = None if scorer.is_ranker else round(
                    float(log_loss(valid["label"].to_numpy(), scores, labels=[0, 1])), 6
                )
                scores_nt = scorer.score(design_matrix(valid_no_title, cols))
                no_title_mrr = round(
                    float(mrr_report(valid_no_title, scores_nt, expected_entries=expected_valid)[METRIC]), 6
                )
                row = {
                    "feature_set": fset,
                    "model": model,
                    "n_features": len(cols),
                    METRIC: report[METRIC],
                    f"{METRIC}_manual": report.get(f"{METRIC}_manual"),
                    "hit@1": report.get("hit@1"),
                    "valid_logloss": ll,
                    f"no_title_{METRIC}": no_title_mrr,
                    "fit_seconds": fit_seconds,
                }
                rows.append(row)
                pd.DataFrame(rows).to_csv(out_csv, index=False)
                append_experiment_log(out, {
                    "step": "grid",
                    "run_name": f"grid_{model}_{fset}",
                    "partition": "valid",
                    "model": model,
                    "feature_set": fset,
                    "params": {},
                    "n_features": len(cols),
                    "excluded_features": [],
                    "max_auto_train": max_auto_train,
                    **report,
                    "valid_logloss": ll,
                    f"no_title_{METRIC}": no_title_mrr,
                    "fit_seconds": fit_seconds,
                    "features": cols,
                })
                ll_str = f"{ll:.6f}" if ll is not None else "None"
                print(
                    f"[GRID {idx:2d}/{total}] {fset} | {model:11s} | {METRIC}={report[METRIC]:.4f} | "
                    f"ll={ll_str:>8s} | no_title={no_title_mrr:.4f} ({fit_seconds:.2f}s)",
                    flush=True,
                )
                del scorer, scores, scores_nt
                gc.collect()
                _malloc_trim()

        del df, valid, valid_no_title
        gc.collect()
        _malloc_trim()

    grid = _sort_grid(pd.DataFrame(rows))
    grid.to_csv(out_csv, index=False)

    best_row = grid.iloc[0]
    best_model = str(best_row["model"])
    best_fset = str(best_row["feature_set"])
    selection = {
        "best_model": best_model,
        "best_fset": best_fset,
        "n_features": int(best_row["n_features"]),
        METRIC: None if pd.isna(best_row[METRIC]) else float(best_row[METRIC]),
        f"{METRIC}_manual": None if pd.isna(best_row.get(f"{METRIC}_manual")) else float(best_row[f"{METRIC}_manual"]),
        "hit@1": None if pd.isna(best_row.get("hit@1")) else float(best_row["hit@1"]),
        "valid_logloss": None if pd.isna(best_row.get("valid_logloss")) else float(best_row["valid_logloss"]),
        f"no_title_{METRIC}": None if pd.isna(best_row.get(f"no_title_{METRIC}")) else float(best_row[f"no_title_{METRIC}"]),
        "fit_seconds": float(best_row["fit_seconds"]),
        "seed": seed,
        "max_auto_train": max_auto_train,
    }
    sel_path = out / BEST_SELECTION_FILE
    sel_path.write_text(json.dumps(selection, indent=2), encoding="utf-8")
    grid[grid["feature_set"] == best_fset].to_csv(out / "model_comparison.csv", index=False)
    grid[grid["model"] == best_model].to_csv(out / f"feature_ablation_{best_model}.csv", index=False)

    print("\n--- Pivot: valid_logloss (valid) ---", flush=True)
    print(grid.pivot(index="feature_set", columns="model", values="valid_logloss").to_string(), flush=True)
    print(f"\n--- Pivot: no_title_{METRIC} (valid) ---", flush=True)
    print(grid.pivot(index="feature_set", columns="model", values=f"no_title_{METRIC}").to_string(), flush=True)
    print(
        f"\n>>> GLOBAL BEST: BEST_MODEL = {best_model} | BEST_FSET = {best_fset} "
        f"(saved -> {sel_path})",
        flush=True,
    )
    return grid


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Full grid evaluation (models x feature sets E1-E7) on validation.")
    parser.add_argument("--features", help="V2 feature run directory (with COMPLETE) or features table "
                                           "(defaults to the shared completed run in data/milestone3/features)")
    parser.add_argument("--splits", default=str(SPLITS_PATH), help="publication_splits.parquet/.csv (or splits.json)")
    parser.add_argument("--labels", help="optional member 2 labels (not needed when features already carry `label`)")
    parser.add_argument("--models", default="",
                        help=f"comma-separated models to evaluate (default: all installed from {','.join(MODEL_NAMES)})")
    parser.add_argument("--feature-sets", default="",
                        help=f"comma-separated V2 feature sets (default: all available from {','.join(FEATURE_SET_CHOICES)})")
    parser.add_argument("--max-auto-pubs", type=int, default=MAX_AUTO_TRAIN_PUBS,
                        help="max automatically labeled train publications (all manual ones are kept); 0 = all")
    parser.add_argument("--out-dir", default=str(PREDICTIONS_DIR / "tuning"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--strict", action="store_true",
                        help="fail if any valid publication or labeled entry is missing from features")
    parser.add_argument("--resume", action="store_true",
                        help="reuse already completed (feature_set, model) rows in full_grid_model_x_fset.csv")
    args = parser.parse_args(argv)

    features = args.features or DEFAULT_PATHS.feature_run()
    models = [m.strip() for m in args.models.split(",") if m.strip()] or None
    fsets = [s.strip() for s in args.feature_sets.split(",") if s.strip()] or None
    run_grid(
        features, args.splits, args.out_dir, args.seed, args.labels,
        args.max_auto_pubs, args.strict, models=models, feature_sets=fsets, resume=args.resume,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
