"""Compare models and tune hyper-parameters on the VALIDATION publications only (metric: MRR@5).

    python -m matching_model.tuning compare --features f.parquet --splits s.json
    python -m matching_model.tuning tune    --features f.parquet --splits s.json --model hgb --trials 30

`compare` fits every installed model with default parameters on `train` and scores it on `valid`.
`tune` random-searches the parameter grid of one model and writes the best parameters to JSON.
The test publications are never read here.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import random
import time

import pandas as pd

from src.m3_paths import DEFAULT_PATHS, SPLITS_PATH, PREDICTIONS_DIR

from .common import (TOP_K, attach_partition, available_models, design_matrix, feature_columns, fit_on_partition,
                     load_splits, load_feature_data, mrr_report, no_candidate_labels, sorted_for_groups, labeled, MODEL_NAMES)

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
                empty_entries=None) -> dict:
    started = time.perf_counter()
    scorer = fit_on_partition(df, model, params, features, "train", seed)
    fit_seconds = time.perf_counter() - started
    valid = sorted_for_groups(labeled(df[df["partition"] == "valid"]))
    scores = scorer.score(design_matrix(valid, features)) if not valid.empty else []
    report = mrr_report(valid, scores, empty_entries=empty_entries)
    if not report["entries"]:
        raise ValueError("No labeled entries in validation")
    report["fit_seconds"] = round(fit_seconds, 2)
    return report


def compare(features_path, splits_path, out_dir="models", seed: int = 42, exclude: list[str] | None = None,
            feature_set: str | None = None) -> pd.DataFrame:
    splits = load_splits(splits_path)
    df = attach_partition(load_feature_data(features_path, ("train", "valid"), feature_set=feature_set), splits)
    empty_entries = no_candidate_labels(features_path, "valid", splits)
    features = feature_columns(df, exclude or [])
    rows = []
    for model in available_models():
        report = score_valid(df, features, model, None, seed, empty_entries)
        rows.append({"model": model, **report})
        print(f"[COMPARE] {model:12s} {METRIC} (valid) = {report[METRIC]:.4f}  ({report['fit_seconds']}s)")
    table = pd.DataFrame(rows).sort_values(METRIC, ascending=False)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    table.to_csv(out / "model_comparison.csv", index=False)
    print(f"[COMPARE] best: {table.iloc[0]['model']}; table -> {out / 'model_comparison.csv'}")
    return table


def tune(features_path, splits_path, model: str, trials: int = 30, out_dir="models", seed: int = 42,
         exclude: list[str] | None = None, feature_set: str | None = None) -> dict:
    if model not in PARAM_GRIDS:
        raise ValueError(f"No parameter grid for '{model}'")
    splits = load_splits(splits_path)
    df = attach_partition(load_feature_data(features_path, ("train", "valid"), feature_set=feature_set), splits)
    empty_entries = no_candidate_labels(features_path, "valid", splits)
    features = feature_columns(df, exclude or [])
    grid = PARAM_GRIDS[model]
    rng = random.Random(seed)
    seen, history = set(), []
    best = {"params": {}, METRIC: -1.0}
    for trial in range(1, trials + 1):
        params = {name: rng.choice(values) for name, values in grid.items()}
        key = json.dumps(params, sort_keys=True)
        if key in seen:
            continue
        seen.add(key)
        report = score_valid(df, features, model, params, seed, empty_entries)
        history.append({"trial": trial, "params": params, METRIC: report[METRIC]})
        marker = ""
        if report[METRIC] > best[METRIC]:
            best, marker = {"params": params, METRIC: report[METRIC]}, "  <- best"
        print(f"[TUNE] {model} trial {trial}/{trials}: {METRIC}={report[METRIC]:.4f} {params}{marker}")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    result = {"model": model, "metric": f"{METRIC} (valid)", "best": best, "trials": history}
    (out / f"best_params_{model}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"[TUNE] best {METRIC}={best[METRIC]:.4f} {best['params']} -> {out / f'best_params_{model}.json'}")
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Model comparison and hyper-parameter tuning on validation.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("compare", "tune"):
        p = sub.add_parser(name)
        p.add_argument("--features", help="Defaults to the shared completed feature run")
        p.add_argument("--splits", default=str(SPLITS_PATH))
        p.add_argument("--out-dir", default=str(PREDICTIONS_DIR / "tuning"))
        p.add_argument("--seed", type=int, default=42)
        p.add_argument("--feature-set", choices=[f"E{i}" for i in range(1, 7)], help="Feature experiment (default E6 for V2)")
        p.add_argument("--exclude-features", default="", help="comma-separated feature columns to leave out")
        if name == "tune":
            p.add_argument("--model", required=True, choices=MODEL_NAMES)
            p.add_argument("--trials", type=int, default=30)
    args = parser.parse_args(argv)
    exclude = [c for c in args.exclude_features.split(",") if c]
    features = args.features or DEFAULT_PATHS.feature_run()
    if args.command == "compare":
        compare(features, args.splits, args.out_dir, args.seed, exclude, args.feature_set)
    else:
        tune(features, args.splits, args.model, args.trials, args.out_dir, args.seed, exclude, args.feature_set)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
