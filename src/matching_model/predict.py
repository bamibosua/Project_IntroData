"""Write the `predictions` table of Milestone 3 (one row per BibTeX entry of the train / valid / test publications).

    python -m matching_model.predict --features f.parquet --splits s.json --model-file models/matcher.joblib \
        [--out data/output/predictions.parquet]

Columns: arxiv_id, partition, citation_key, groundtruth_arxiv_id (nullable), cand_1 .. cand_5 (nullable).
"""

from __future__ import annotations

import argparse
from pathlib import Path

import joblib
import pandas as pd

from src.m3_paths import DEFAULT_PATHS, SPLITS_PATH, MODEL_PATH, PREDICTIONS_PATH

from .common import (CAND_COLUMN, ENTRY_KEYS, LABEL_COLUMN, TOP_K, attach_partition, design_matrix, load_splits,
                     load_feature_data, load_table, rank_candidates, save_table)

COLUMNS = ["arxiv_id", "partition", "citation_key", "groundtruth_arxiv_id", *[f"cand_{i}" for i in range(1, TOP_K + 1)]]


def build_predictions(features_path, splits_path, model_file, bibtex_path=None) -> pd.DataFrame:
    bundle = joblib.load(model_file)
    splits = load_splits(splits_path)
    run = Path(features_path)
    df = attach_partition(load_feature_data(run, required_features=bundle["features"]), splits)
    df = df.sort_values(ENTRY_KEYS + [CAND_COLUMN], kind="stable").reset_index(drop=True)
    scores = bundle["scorer"].score(design_matrix(df, bundle["features"])) if not df.empty else []

    top = rank_candidates(df, scores, TOP_K)
    truth = (df[df[LABEL_COLUMN] == 1].drop_duplicates(ENTRY_KEYS)[ENTRY_KEYS + [CAND_COLUMN]]
             .rename(columns={CAND_COLUMN: "groundtruth_arxiv_id"}))
    entries = df[ENTRY_KEYS + ["partition"]].drop_duplicates(ENTRY_KEYS)
    all_entries = run / "entry_index.parquet" if run.is_dir() else bibtex_path
    if all_entries is not None:
        # Include entries with no candidate reference so that the output covers the entire selected pool.
        entry_columns = [*ENTRY_KEYS, "partition"] if run.is_dir() else ENTRY_KEYS
        every = attach_partition(load_table(all_entries)[entry_columns].drop_duplicates(), splits)
        entries = pd.concat([entries, every[ENTRY_KEYS + ["partition"]]]).drop_duplicates(ENTRY_KEYS)
    out = entries.merge(top, on=ENTRY_KEYS, how="left").merge(truth, on=ENTRY_KEYS, how="left")
    out = out[COLUMNS].sort_values(["arxiv_id", "citation_key"]).reset_index(drop=True)
    for column in COLUMNS:  # flat, primitive string columns; missing values stay null
        out[column] = out[column].astype("string")
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Create the predictions table.")
    parser.add_argument("--features", help="Defaults to the shared completed feature run")
    parser.add_argument("--splits", default=str(SPLITS_PATH))
    parser.add_argument("--model-file", default=str(MODEL_PATH))
    parser.add_argument("--bibtex", help="bibtex table (arxiv_id, citation_key) so that entries without any "
                                         "candidate reference still get a row")
    parser.add_argument("--out", default=str(PREDICTIONS_PATH))
    args = parser.parse_args(argv)
    table = build_predictions(args.features or DEFAULT_PATHS.feature_run(), args.splits, args.model_file, args.bibtex)
    save_table(table, Path(args.out))
    counts = table["partition"].value_counts().to_dict()
    print(f"[PREDICT] {len(table):,} entries {counts} -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
