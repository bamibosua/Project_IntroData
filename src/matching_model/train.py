"""Train ONE model on the training publications.

    python -m matching_model.train --features features.parquet --splits publication_splits.parquet \
        --labels manual_labels.parquet,auto_labels.parquet --model hgb \
        [--params '{"learning_rate": 0.05}'] [--max-auto-pubs 3000] [--out models/matcher.joblib]

Only labeled entries of the `train` publications are read and used; valid / test are never touched here.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

import joblib

from .common import MODEL_NAMES, feature_columns, fit_on_partition, labeled, load_dataset
from .config import MAX_AUTO_TRAIN_PUBS


def train(features_path, splits_path, model: str = "hgb", params: dict | None = None,
          out: str | Path = "models/matcher.joblib", seed: int = 42, exclude: list[str] | None = None,
          labels_path=None, max_auto_train: int | None = MAX_AUTO_TRAIN_PUBS) -> dict:
    df = load_dataset(features_path, splits_path, labels_path, ("train",), max_auto_train, seed)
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
        "excluded_features": list(exclude or []),
        "model": model,
        "params": params or {},
        "max_auto_train": max_auto_train,
        "seed": seed,
        "train_labeled_rows": n_rows,
    }, out)
    print(f"[TRAIN] {model} fitted on {n_rows:,} labeled train rows, {len(features)} features, "
          f"{seconds:.1f}s -> {out}")
    return {"model": model, "features": features, "train_seconds": seconds, "path": str(out)}


def add_data_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--features", required=True, help="features table (.parquet/.jsonl/.csv) of member 3")
    parser.add_argument("--splits", required=True, help="publication_splits.parquet/.csv (or splits.json) of member 2")
    parser.add_argument("--labels", help="member 2's labeled_entries.parquet, or 'manual_labels.parquet,auto_labels.parquet'"
                                         " (not needed when the features table already has a `label` column)")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Train the reference matching model.")
    add_data_arguments(parser)
    parser.add_argument("--model", default="hgb", choices=MODEL_NAMES)
    parser.add_argument("--params", default="{}", help="JSON of model hyper-parameters")
    parser.add_argument("--out", default="models/matcher.joblib")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max-auto-pubs", type=int, default=MAX_AUTO_TRAIN_PUBS,
                        help="max automatically labeled train publications (all manual ones are kept); 0 = all")
    parser.add_argument("--exclude-features", default="",
                        help="comma-separated feature columns to leave out (e.g. the auto-labeler's own score)")
    args = parser.parse_args(argv)
    exclude = [c for c in args.exclude_features.split(",") if c]
    train(args.features, args.splits, args.model, json.loads(args.params), args.out, args.seed, exclude,
          args.labels, args.max_auto_pubs)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
