"""Train ONE model on the training publications.

    python -m src.m3.matching_model.train [--features data/milestone3/features/run_...] \
        [--splits data/milestone3/labels/publication_splits.parquet] [--feature-set E6] \
        [--model hgb] [--params '{"learning_rate": 0.05}'] [--max-auto-pubs 3000]

Only labeled entries of the `train` publications are read and used; valid / test are never touched here.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

import joblib

try:
    from src.m3.paths import DEFAULT_PATHS, MODEL_PATH, PREDICTIONS_DIR, SPLITS_PATH
except ImportError:
    from m3.paths import DEFAULT_PATHS, MODEL_PATH, PREDICTIONS_DIR, SPLITS_PATH

from .common import (DEFAULT_FEATURE_SET, FEATURE_SET_CHOICES, MODEL_NAMES, feature_columns, fit_on_partition,
                     labeled, load_dataset)
from .config import MAX_AUTO_TRAIN_PUBS
from .grid import load_best_params, load_best_selection


def train(features_path, splits_path, model: str = "hgb", params: dict | None = None,
          out: str | Path = MODEL_PATH, seed: int = 42, exclude: list[str] | None = None,
          feature_set: str | None = None, labels_path=None,
          max_auto_train: int | None = MAX_AUTO_TRAIN_PUBS) -> dict:
    df = load_dataset(features_path, splits_path, labels_path, ("train",), max_auto_train, seed,
                      feature_set=feature_set)
    features = feature_columns(df, exclude or [])
    n_rows = len(labeled(df))
    started = time.perf_counter()
    scorer = fit_on_partition(df, model, params, features, "train", seed)
    seconds = time.perf_counter() - started
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({
        "scorer": scorer,
        "features": features,
        "feature_set": feature_set or DEFAULT_FEATURE_SET,
        "excluded_features": list(exclude or []),
        "model": model,
        "params": params or {},
        "max_auto_train": max_auto_train,
        "seed": seed,
        "train_labeled_rows": n_rows,
    }, out)
    print(f"[TRAIN] {model} ({feature_set or DEFAULT_FEATURE_SET}) fitted on {n_rows:,} labeled train rows, "
          f"{len(features)} features, {seconds:.1f}s -> {out}")
    return {"model": model, "feature_set": feature_set or DEFAULT_FEATURE_SET, "features": features,
            "train_seconds": seconds, "path": str(out)}


def add_data_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--features", help="V2 feature run directory (with COMPLETE) or features table "
                                           "(defaults to the shared completed run in data/milestone3/features)")
    parser.add_argument("--splits", default=str(SPLITS_PATH), help="publication_splits.parquet/.csv (or splits.json)")
    parser.add_argument("--labels", help="optional member 2 labels (labeled_entries.parquet or manual,auto); "
                                         "not needed when features already carry `label`")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Train the reference matching model.")
    add_data_arguments(parser)
    parser.add_argument("--model", default="hgb", choices=(*MODEL_NAMES, "auto"),
                        help="model name, or 'auto' to load best_selection.json from --tuning-dir")
    parser.add_argument("--params", default="{}",
                        help="JSON of model hyper-parameters, or 'auto' to load best_params_<model>.json")
    parser.add_argument("--out", default=str(MODEL_PATH))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--feature-set", choices=(*FEATURE_SET_CHOICES, "auto"),
                        help=f"V2 feature set from Parquet metadata (default: {DEFAULT_FEATURE_SET}), "
                             "or 'auto' to load best_selection.json from --tuning-dir")
    parser.add_argument("--tuning-dir", default=str(PREDICTIONS_DIR / "tuning"),
                        help="directory with best_selection.json / best_params_<model>.json for 'auto' options")
    parser.add_argument("--max-auto-pubs", type=int, default=MAX_AUTO_TRAIN_PUBS,
                        help="max automatically labeled train publications (all manual ones are kept); 0 = all")
    parser.add_argument("--exclude-features", default="",
                        help="comma-separated feature columns to leave out")
    args = parser.parse_args(argv)
    exclude = [c for c in args.exclude_features.split(",") if c]
    features = args.features or DEFAULT_PATHS.feature_run()

    model = args.model
    feature_set = args.feature_set
    auto_used = False
    if model == "auto" or feature_set == "auto":
        best_model, best_fset = load_best_selection(args.tuning_dir)
        if model == "auto":
            model = best_model
        if feature_set == "auto":
            feature_set = best_fset
        auto_used = True
    if args.params.strip().lower() == "auto":
        params = load_best_params(model, args.tuning_dir)
        auto_used = True
    else:
        try:
            params = json.loads(args.params)
        except json.JSONDecodeError:
            parser.error("--params must be a valid JSON object (or 'auto')")
        if not isinstance(params, dict):
            parser.error("--params must be a JSON object")
    if auto_used:
        print(
            f"[AUTO] Resolved from {args.tuning_dir}: model={model}, "
            f"feature_set={feature_set or DEFAULT_FEATURE_SET}, params={params}",
            flush=True,
        )

    train(features, args.splits, model, params, args.out, args.seed, exclude,
          feature_set, args.labels, args.max_auto_pubs)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
