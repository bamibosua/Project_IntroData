"""Train ONE model on the training publications.

    python -m matching_model.train --features features.parquet --splits splits.json --model hgb \
        [--params '{"learning_rate": 0.05}'] [--out models/matcher.joblib]

Only labeled entries of the `train` publications are used; valid / test are never touched here.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

import joblib

from src.m3_paths import DEFAULT_PATHS, SPLITS_PATH, MODEL_PATH

from .common import attach_partition, feature_columns, fit_on_partition, load_splits, load_feature_data, MODEL_NAMES


def train(features_path, splits_path, model: str = "hgb", params: dict | None = None,
          out: str | Path = "models/matcher.joblib", seed: int = 42, exclude: list[str] | None = None,
          feature_set: str | None = None) -> dict:
    df = attach_partition(load_feature_data(features_path, ("train",), feature_set=feature_set), load_splits(splits_path))
    features = feature_columns(df, exclude or [])
    started = time.perf_counter()
    scorer = fit_on_partition(df, model, params, features, "train", seed)
    seconds = time.perf_counter() - started
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({"scorer": scorer, "features": features, "model": model, "params": params or {}}, out)
    print(f"[TRAIN] {model} fitted on {int((df['partition'] == 'train').sum()):,} train rows, "
          f"{len(features)} features, {seconds:.1f}s -> {out}")
    return {"model": model, "features": features, "train_seconds": seconds, "path": str(out)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Train the reference matching model.")
    parser.add_argument("--features", help="Features table or completed M3 run (defaults to the shared run)")
    parser.add_argument("--splits", default=str(SPLITS_PATH), help="Publication splits from member 2")
    parser.add_argument("--model", default="hgb", choices=MODEL_NAMES)
    parser.add_argument("--params", default="{}", help="JSON of model hyper-parameters")
    parser.add_argument("--out", default=str(MODEL_PATH))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--feature-set", choices=[f"E{i}" for i in range(1, 7)], help="Feature experiment (default E6 for V2)")
    parser.add_argument("--exclude-features", default="",
                        help="comma-separated feature columns to leave out (e.g. the auto-labeler's own score)")
    args = parser.parse_args(argv)
    exclude = [c for c in args.exclude_features.split(",") if c]
    train(args.features or DEFAULT_PATHS.feature_run(), args.splits, args.model, json.loads(args.params), args.out, args.seed, exclude, args.feature_set)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
