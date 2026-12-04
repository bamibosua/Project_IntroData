"""Compare models and tune hyper-parameters on the VALIDATION publications only (metric: MRR@5).

    python -m src.m3.matching_model.tuning compare [--features run_...] [--feature-set E6]
    python -m src.m3.matching_model.tuning tune    [--features run_...] --model hgb --trials 30
    python -m src.m3.matching_model.tuning identifier-ablation [--features run_...] --model hgb

`compare` fits every installed model with default parameters on `train` and scores it on `valid`.
`tune` random-searches the parameter grid of one model and writes the best parameters to JSON.
Only train + valid publications are read: the test publications are never loaded here.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import random
import time

import pandas as pd
from sklearn.metrics import log_loss

try:
    from src.m3.paths import DEFAULT_PATHS, PREDICTIONS_DIR
    from src.m3.features.feature_selection import (
        EPRINT_ARXIV_ID_MATCH, EPRINT_FEATURE_SET, IDENTIFIER_FEATURES,
    )
except ImportError:
    from m3.paths import DEFAULT_PATHS, PREDICTIONS_DIR
    from m3.features.feature_selection import (
        EPRINT_ARXIV_ID_MATCH, EPRINT_FEATURE_SET, IDENTIFIER_FEATURES,
    )

from .common import (DEFAULT_FEATURE_SET, FEATURE_SET_CHOICES, MODEL_NAMES, TOP_K, append_experiment_log,
                     available_models, check_coverage, design_matrix, feature_columns, fit_on_partition, labeled,
                     load_dataset, load_labels, load_splits, mrr_report, sorted_for_groups)
from .config import MAX_AUTO_TRAIN_PUBS
from .grid import load_best_params, load_best_selection
from .train import add_data_arguments

METRIC = f"MRR@{TOP_K}"

PARAM_GRIDS: dict[str, dict[str, list]] = {
    "logreg": {"C": [0.01, 0.1, 1, 10, 100]},
    "hgb": {"learning_rate": [0.03, 0.05, 0.1, 0.2], "max_iter": [100, 200, 400],
            "max_leaf_nodes": [15, 31, 63], "l2_regularization": [0.0, 0.1, 1.0]},
    "lgbm": {"n_estimators": [200, 400, 800], "learning_rate": [0.03, 0.05, 0.1], "num_leaves": [15, 31, 63],
             "min_child_samples": [5, 20, 50], "subsample": [0.8, 1.0], "colsample_bytree": [0.8, 1.0]},
    "xgb": {"n_estimators": [200, 400, 800], "learning_rate": [0.03, 0.05, 0.1], "max_depth": [3, 5, 7],
            "subsample": [0.8, 1.0], "colsample_bytree": [0.8, 1.0]},
}
PARAM_GRIDS["lgbm_ranker"] = PARAM_GRIDS["lgbm"]
PARAM_GRIDS["xgb_ranker"] = PARAM_GRIDS["xgb"]


def _rank_key(report: dict) -> tuple[float, float, float]:
    """Primary: MRR@5; tie-breakers: MRR@5_manual, then -valid_logloss (better probability separation)."""
    mrr = float(report.get(METRIC) if report.get(METRIC) is not None else -1.0)
    manual = float(report.get(f"{METRIC}_manual") if report.get(f"{METRIC}_manual") is not None else -1.0)
    ll = report.get("valid_logloss")
    return (mrr, manual, -float(ll) if ll is not None else 0.0)


def score_valid(df: pd.DataFrame, features: list[str], model: str, params: dict | None, seed: int,
                expected_valid: pd.DataFrame | None = None) -> dict:
    started = time.perf_counter()
    scorer = fit_on_partition(df, model, params, features, "train", seed)
    fit_seconds = time.perf_counter() - started
    valid = sorted_for_groups(labeled(df[df["partition"] == "valid"]))
    scores = scorer.score(design_matrix(valid, features))
    report = mrr_report(valid, scores, expected_entries=expected_valid)
    report["valid_logloss"] = None if scorer.is_ranker else round(
        float(log_loss(valid["label"].to_numpy(), scores, labels=[0, 1])), 6
    )
    report["fit_seconds"] = round(fit_seconds, 2)
    return report


def compare(features_path, splits_path, out_dir=PREDICTIONS_DIR / "tuning", seed: int = 42,
            exclude: list[str] | None = None, feature_set: str | None = None, labels_path=None,
            max_auto_train: int | None = MAX_AUTO_TRAIN_PUBS, strict: bool = False,
            run_name: str = "", models: list[str] | None = None) -> pd.DataFrame:
    splits = load_splits(splits_path)
    labels = load_labels(labels_path) if labels_path else None
    df = load_dataset(features_path, splits_path, labels_path, ("train", "valid"), max_auto_train, seed,
                      feature_set=feature_set)
    expected_valid = check_coverage(df, splits, labels, "valid", strict=strict, features_path=features_path)
    features = feature_columns(df, exclude or [])
    fset = feature_set or DEFAULT_FEATURE_SET
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if models:
        unknown = [m for m in models if m not in MODEL_NAMES]
        if unknown:
            raise ValueError(f"Unknown model(s) {unknown}. Choose from {list(MODEL_NAMES)}")
        chosen_models = models
    else:
        chosen_models = available_models()
    rows = []
    for model in chosen_models:
        report = score_valid(df, features, model, None, seed, expected_valid)
        rows.append({"model": model, "feature_set": fset, **report})
        append_experiment_log(out, {
            "step": "compare", "run_name": run_name or f"compare_{model}_{fset}", "partition": "valid",
            "model": model, "feature_set": fset, "params": {}, "n_features": len(features),
            "excluded_features": list(exclude or []), "max_auto_train": max_auto_train,
            **report, "features": features,
        })
        manual = report.get(f"{METRIC}_manual")
        hit1 = report.get("hit@1")
        mrr_val = report.get(METRIC)
        mrr_str = f"{mrr_val:.4f}" if mrr_val is not None else "None"
        print(f"[COMPARE] {model:12s} ({fset}) {METRIC} (valid) = {mrr_str}"
              + (f"  hit@1 = {hit1:.4f}" if hit1 is not None else "")
              + (f"  manual = {manual:.4f}" if manual is not None else "") + f"  ({report['fit_seconds']}s)")
    table = pd.DataFrame(rows).sort_values(
        [METRIC, f"{METRIC}_manual", "valid_logloss"], ascending=[False, False, True], na_position="last",
    ) if f"{METRIC}_manual" in pd.DataFrame(rows).columns else pd.DataFrame(rows).sort_values(METRIC, ascending=False)
    table.to_csv(out / "model_comparison.csv", index=False)
    print(f"[COMPARE] best: {table.iloc[0]['model']}; table -> {out / 'model_comparison.csv'}; "
          f"log -> {out / 'experiment_log.csv'}")
    return table


def tune(features_path, splits_path, model: str, trials: int = 30, out_dir=PREDICTIONS_DIR / "tuning",
         seed: int = 42, exclude: list[str] | None = None, feature_set: str | None = None, labels_path=None,
         max_auto_train: int | None = MAX_AUTO_TRAIN_PUBS, strict: bool = False, run_name: str = "") -> dict:
    if model not in PARAM_GRIDS:
        raise ValueError(f"No parameter grid for '{model}'")
    splits = load_splits(splits_path)
    labels = load_labels(labels_path) if labels_path else None
    df = load_dataset(features_path, splits_path, labels_path, ("train", "valid"), max_auto_train, seed,
                      feature_set=feature_set)
    expected_valid = check_coverage(df, splits, labels, "valid", strict=strict, features_path=features_path)
    features = feature_columns(df, exclude or [])
    fset = feature_set or DEFAULT_FEATURE_SET
    grid = PARAM_GRIDS[model]
    rng = random.Random(seed)
    seen, history = set(), []
    best = {"params": {}, METRIC: -1.0}
    best_key = (-1.0, -1.0, float("-inf"))
    best_report: dict = {}
    for trial in range(1, trials + 1):
        params = {name: rng.choice(values) for name, values in grid.items()}
        key = json.dumps(params, sort_keys=True)
        if key in seen:
            continue
        seen.add(key)
        report = score_valid(df, features, model, params, seed, expected_valid)
        entry = {"trial": trial, "params": params, METRIC: report[METRIC],
                 f"{METRIC}_manual": report.get(f"{METRIC}_manual"),
                 f"{METRIC}_auto": report.get(f"{METRIC}_auto"),
                 "valid_logloss": report.get("valid_logloss")}
        history.append(entry)
        marker = ""
        score_key = _rank_key(report)
        if score_key > best_key:
            best_key = score_key
            best = {"params": params, METRIC: report[METRIC],
                    f"{METRIC}_manual": entry[f"{METRIC}_manual"],
                    f"{METRIC}_auto": entry[f"{METRIC}_auto"],
                    "valid_logloss": entry["valid_logloss"]}
            best_report = report
            marker = "  <- best"
        manual = entry[f"{METRIC}_manual"]
        ll = entry["valid_logloss"]
        print(f"[TUNE] {model} ({fset}) trial {trial}/{trials}: {METRIC}={report[METRIC]:.4f}"
              + (f" (manual={manual:.4f}" + (f", logloss={ll:.4f}" if ll is not None else "") + ")"
                 if manual is not None else "") + f" {params}{marker}")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    result = {"model": model, "feature_set": fset, "metric": f"{METRIC} (valid)", "n_features": len(features),
              "excluded_features": list(exclude or []), "best": best, "trials": history}
    (out / f"best_params_{model}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    append_experiment_log(out, {
        "step": "tune_best", "run_name": run_name or f"tune_{model}_{fset}", "partition": "valid",
        "model": model, "feature_set": fset, "params": best["params"], "n_features": len(features),
        "excluded_features": list(exclude or []), "max_auto_train": max_auto_train,
        "trials_run": len(history), **best_report, "features": features,
    })
    print(f"[TUNE] best {METRIC}={best[METRIC]:.4f} {best['params']} -> {out / f'best_params_{model}.json'}")
    return result


def identifier_ablation(features_path, splits_path, model: str = "hgb", params: dict | None = None,
                        out_dir=PREDICTIONS_DIR / "tuning", seed: int = 42, labels_path=None,
                        max_auto_train: int | None = MAX_AUTO_TRAIN_PUBS, strict: bool = False,
                        run_name: str = "") -> pd.DataFrame:
    """Fit four identifier configurations on the same candidates, labels and split."""
    splits = load_splits(splits_path)
    labels = load_labels(labels_path) if labels_path else None
    df = load_dataset(features_path, splits_path, labels_path, ("train", "valid"), max_auto_train, seed,
                      feature_set=EPRINT_FEATURE_SET)
    expected_valid = check_coverage(df, splits, labels, "valid", strict=strict, features_path=features_path)
    features = feature_columns(df)
    missing = set(IDENTIFIER_FEATURES).difference(features)
    if missing:
        raise ValueError(f"Missing identifier columns for ablation: {sorted(missing)}")
    supported = df.loc[df["label"].notna() & df[EPRINT_ARXIV_ID_MATCH].notna(), "partition"].value_counts()
    unsupported = [partition for partition in ("train", "valid") if not supported.get(partition, 0)]
    if unsupported:
        raise ValueError(
            f"No labeled candidate pair with usable eprint in {', '.join(unsupported)}. "
            "Check the cleaned BibTeX eprint/archives and the feature run; "
            "increase --max-auto-pubs if sampling excluded supported train publications."
        )

    # [THÊM] Giữ các feature khác và cùng một mẫu khi bật/tắt riêng DOI và eprint.
    combined, doi, eprint = IDENTIFIER_FEATURES
    configurations = (
        ("combined_only", (combined,)),
        ("combined_doi", (combined, doi)),
        ("combined_eprint", (combined, eprint)),
        ("all_three", IDENTIFIER_FEATURES),
    )
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for name, identifiers in configurations:
        excluded = [feature for feature in IDENTIFIER_FEATURES if feature not in identifiers]
        selected = [feature for feature in features if feature not in excluded]
        report = score_valid(df, selected, model, params, seed, expected_valid)
        record = {
            "configuration": name, "model": model, "feature_set": EPRINT_FEATURE_SET, "seed": seed,
            "n_features": len(selected), "identifiers": ", ".join(identifiers),
            "train_pairs_with_eprint": int(supported["train"]),
            "valid_pairs_with_eprint": int(supported["valid"]),
            **report,
        }
        rows.append(record)
        append_experiment_log(out, {
            "step": "identifier_ablation", "run_name": run_name or f"identifier_ablation_{model}",
            "partition": "valid", "params": params or {}, "excluded_features": excluded,
            "max_auto_train": max_auto_train, "features": selected, **record,
        })
        print(f"[IDENTIFIER ABLATION] {name:16s} {METRIC}={report[METRIC]} "
              f"manual={report.get(f'{METRIC}_manual')} hit@1={report.get('hit@1')}")
    table = pd.DataFrame(rows)
    path = out / "identifier_ablation.csv"
    table.to_csv(path, index=False)
    print(f"[IDENTIFIER ABLATION] Results -> {path}")
    return table


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Model comparison and hyper-parameter tuning on validation.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("compare", "tune", "identifier-ablation"):
        p = sub.add_parser(name)
        add_data_arguments(p)
        if name != "identifier-ablation":
            p.add_argument("--feature-set", choices=(*FEATURE_SET_CHOICES, "auto"),
                           help=f"V2 feature set from Parquet metadata (default: {DEFAULT_FEATURE_SET}), "
                                "or 'auto' to load best_selection.json from --out-dir")
            p.add_argument("--exclude-features", default="", help="comma-separated feature columns to leave out")
        p.add_argument("--max-auto-pubs", type=int, default=MAX_AUTO_TRAIN_PUBS,
                       help="max automatically labeled train publications (all manual ones are kept); 0 = all")
        p.add_argument("--out-dir", default=str(PREDICTIONS_DIR / "tuning"))
        p.add_argument("--run-name", default="", help="label recorded in experiment_log.csv")
        p.add_argument("--seed", type=int, default=42)
        p.add_argument("--strict", action="store_true",
                       help="fail if any valid publication or labeled entry is missing from features")
        if name == "compare":
            p.add_argument("--models", default="",
                           help=f"comma-separated models to compare (default: all installed from {','.join(MODEL_NAMES)})")
        if name == "tune":
            p.add_argument("--model", required=True, choices=(*MODEL_NAMES, "auto"),
                           help="model name, or 'auto' to load best_selection.json from --out-dir")
            p.add_argument("--trials", type=int, default=30)
        if name == "identifier-ablation":
            p.add_argument("--model", default="hgb", choices=(*MODEL_NAMES, "auto"),
                           help="model name, or 'auto' to load best_selection.json from --out-dir")
            p.add_argument("--params", default="{}",
                           help="JSON of model hyper-parameters shared by all variants (or 'auto')")
    args = parser.parse_args(argv)
    features = args.features or DEFAULT_PATHS.feature_run()

    model = getattr(args, "model", None)
    feature_set = getattr(args, "feature_set", None)
    if model == "auto" or feature_set == "auto":
        best_model, best_fset = load_best_selection(args.out_dir)
        if model == "auto":
            model = best_model
        if feature_set == "auto":
            feature_set = best_fset
        print(f"[AUTO] Resolved from {args.out_dir}: model={model}, feature_set={feature_set}", flush=True)

    if args.command == "identifier-ablation":
        if args.params.strip().lower() == "auto":
            params = load_best_params(model, args.out_dir)
            print(f"[AUTO] Loaded params for {model}: {params}", flush=True)
        else:
            try:
                params = json.loads(args.params)
            except json.JSONDecodeError:
                parser.error("--params must be a valid JSON object (or 'auto')")
            if not isinstance(params, dict):
                parser.error("--params must be a JSON object")
        identifier_ablation(features, args.splits, model, params, args.out_dir, args.seed,
                            args.labels, args.max_auto_pubs, args.strict, args.run_name)
        return 0
    exclude = [c for c in args.exclude_features.split(",") if c]
    if args.command == "compare":
        models = [m.strip() for m in args.models.split(",") if m.strip()] or None
        compare(features, args.splits, args.out_dir, args.seed, exclude, feature_set, args.labels,
                args.max_auto_pubs, args.strict, args.run_name, models=models)
    else:
        tune(features, args.splits, model, args.trials, args.out_dir, args.seed, exclude, feature_set,
             args.labels, args.max_auto_pubs, args.strict, args.run_name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
