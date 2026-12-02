"""Compare models and tune hyper-parameters on the VALIDATION publications only (metric: MRR@5).

    python -m matching_model.tuning compare --features f.parquet --splits s.parquet --labels l.parquet
    python -m matching_model.tuning tune    --features f.parquet --splits s.parquet --labels l.parquet \
        --model hgb --trials 30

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

from .common import (TOP_K, append_experiment_log, available_models, check_coverage, design_matrix, feature_columns,
                     fit_on_partition, labeled, load_dataset, load_labels, load_splits, mrr_report, sorted_for_groups,
                     MODEL_NAMES)
from .config import MAX_AUTO_TRAIN_PUBS
from .train import add_data_arguments

METRIC = f"MRR@{TOP_K}"

PARAM_GRIDS: dict[str, dict[str, list]] = {
    "logreg": {"C": [0.01, 0.1, 1, 10, 100]},
    "rf": {"max_depth": [None, 6, 10, 16], "min_samples_leaf": [1, 3, 5], "max_features": ["sqrt", 0.5]},
    "hgb": {"learning_rate": [0.03, 0.05, 0.1, 0.2], "max_iter": [100, 200, 400],
            "max_leaf_nodes": [15, 31, 63], "l2_regularization": [0.0, 0.1, 1.0]},
    "lgbm": {"n_estimators": [200, 400, 800], "learning_rate": [0.03, 0.05, 0.1], "num_leaves": [15, 31, 63],
             "min_child_samples": [5, 20, 50], "subsample": [0.8, 1.0], "colsample_bytree": [0.8, 1.0]},
    "xgb": {"n_estimators": [200, 400, 800], "learning_rate": [0.03, 0.05, 0.1], "max_depth": [3, 5, 7],
            "subsample": [0.8, 1.0], "colsample_bytree": [0.8, 1.0]},
}
PARAM_GRIDS["lgbm_ranker"] = PARAM_GRIDS["lgbm"]
PARAM_GRIDS["xgb_ranker"] = PARAM_GRIDS["xgb"]


def score_valid(df: pd.DataFrame, features: list[str], model: str, params: dict | None, seed: int,
                expected_valid: pd.DataFrame | None = None) -> dict:
    started = time.perf_counter()
    scorer = fit_on_partition(df, model, params, features, "train", seed)
    fit_seconds = time.perf_counter() - started
    valid = sorted_for_groups(labeled(df[df["partition"] == "valid"]))
    report = mrr_report(valid, scorer.score(design_matrix(valid, features)), expected_entries=expected_valid)
    report["fit_seconds"] = round(fit_seconds, 2)
    return report


def compare(features_path, splits_path, out_dir="models", seed: int = 42, exclude: list[str] | None = None,
            labels_path=None, max_auto_train: int | None = MAX_AUTO_TRAIN_PUBS, strict: bool = False,
            run_name: str = "") -> pd.DataFrame:
    splits = load_splits(splits_path)
    labels = load_labels(labels_path) if labels_path else None
    df = load_dataset(features_path, splits_path, labels_path, ("train", "valid"), max_auto_train, seed)
    expected_valid = check_coverage(df, splits, labels, "valid", strict=strict)
    features = feature_columns(df, exclude or [])
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for model in available_models():
        report = score_valid(df, features, model, None, seed, expected_valid)
        rows.append({"model": model, **report})
        append_experiment_log(out, {
            "step": "compare", "run_name": run_name or f"compare_{model}", "partition": "valid",
            "model": model, "params": {}, "n_features": len(features), "excluded_features": list(exclude or []),
            "max_auto_train": max_auto_train, **report, "features": features,
        })
        manual = report.get(f"{METRIC}_manual")
        oracle = report.get(f"{METRIC}_oracle_ceiling")
        print(f"[COMPARE] {model:12s} {METRIC} (valid) = {report[METRIC]:.4f}"
              + (f" / oracle {oracle:.4f}" if oracle is not None else "")
              + (f"  manual = {manual:.4f}" if manual is not None else "") + f"  ({report['fit_seconds']}s)")
    table = pd.DataFrame(rows).sort_values(METRIC, ascending=False)
    table.to_csv(out / "model_comparison.csv", index=False)
    print(f"[COMPARE] best: {table.iloc[0]['model']}; table -> {out / 'model_comparison.csv'}; log -> {out / 'experiment_log.csv'}")
    return table


def tune(features_path, splits_path, model: str, trials: int = 30, out_dir="models", seed: int = 42,
         exclude: list[str] | None = None, labels_path=None, max_auto_train: int | None = MAX_AUTO_TRAIN_PUBS,
         strict: bool = False, run_name: str = "") -> dict:
    if model not in PARAM_GRIDS:
        raise ValueError(f"No parameter grid for '{model}'")
    splits = load_splits(splits_path)
    labels = load_labels(labels_path) if labels_path else None
    df = load_dataset(features_path, splits_path, labels_path, ("train", "valid"), max_auto_train, seed)
    expected_valid = check_coverage(df, splits, labels, "valid", strict=strict)
    features = feature_columns(df, exclude or [])
    grid = PARAM_GRIDS[model]
    rng = random.Random(seed)
    seen, history = set(), []
    best = {"params": {}, METRIC: -1.0}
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
                 f"{METRIC}_auto": report.get(f"{METRIC}_auto")}
        history.append(entry)
        marker = ""
        if report[METRIC] > best[METRIC]:
            best = {"params": params, METRIC: report[METRIC],
                    f"{METRIC}_manual": entry[f"{METRIC}_manual"],
                    f"{METRIC}_auto": entry[f"{METRIC}_auto"]}
            best_report = report
            marker = "  <- best"
        manual = entry[f"{METRIC}_manual"]
        print(f"[TUNE] {model} trial {trial}/{trials}: {METRIC}={report[METRIC]:.4f}"
              + (f" (manual={manual:.4f})" if manual is not None else "") + f" {params}{marker}")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    result = {"model": model, "metric": f"{METRIC} (valid)", "n_features": len(features),
              "excluded_features": list(exclude or []), "best": best, "trials": history}
    (out / f"best_params_{model}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    append_experiment_log(out, {
        "step": "tune_best", "run_name": run_name or f"tune_{model}", "partition": "valid",
        "model": model, "params": best["params"], "n_features": len(features),
        "excluded_features": list(exclude or []), "max_auto_train": max_auto_train,
        "trials_run": len(history), **best_report, "features": features,
    })
    print(f"[TUNE] best {METRIC}={best[METRIC]:.4f} {best['params']} -> {out / f'best_params_{model}.json'}")
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Model comparison and hyper-parameter tuning on validation.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("compare", "tune"):
        p = sub.add_parser(name)
        add_data_arguments(p)
        p.add_argument("--max-auto-pubs", type=int, default=MAX_AUTO_TRAIN_PUBS,
                       help="max automatically labeled train publications (all manual ones are kept); 0 = all")
        p.add_argument("--out-dir", default="models")
        p.add_argument("--run-name", default="", help="label recorded in experiment_log.csv")
        p.add_argument("--seed", type=int, default=42)
        p.add_argument("--exclude-features", default="", help="comma-separated feature columns to leave out")
        p.add_argument("--strict", action="store_true",
                       help="fail if any valid publication or labeled entry is missing from features.parquet")
        if name == "tune":
            p.add_argument("--model", required=True, choices=MODEL_NAMES)
            p.add_argument("--trials", type=int, default=30)
    args = parser.parse_args(argv)
    exclude = [c for c in args.exclude_features.split(",") if c]
    if args.command == "compare":
        compare(args.features, args.splits, args.out_dir, args.seed, exclude, args.labels, args.max_auto_pubs,
                args.strict, args.run_name)
    else:
        tune(args.features, args.splits, args.model, args.trials, args.out_dir, args.seed, exclude, args.labels,
             args.max_auto_pubs, args.strict, args.run_name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
