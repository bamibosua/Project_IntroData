"""Evaluate a trained matcher with MRR@5 and list the entries it gets wrong.

    python -m matching_model.evaluate --features f.parquet --splits s.json --model-file models/matcher.joblib \
        [--partition test] [--out-dir results]

Run it on `valid` while iterating on features and on `test` once, at the very end.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import joblib
import pandas as pd

from .common import (CAND_COLUMN, ENTRY_KEYS, TOP_K, attach_partition, design_matrix, labeled, load_splits,
                     load_table, mrr_report, rank_candidates, reciprocal_ranks, sorted_for_groups)


def evaluate(features_path, splits_path, model_file, partition: str = "test", out_dir="results") -> dict:
    bundle = joblib.load(model_file)
    df = attach_partition(load_table(features_path), load_splits(splits_path))
    part = sorted_for_groups(labeled(df[df["partition"] == partition]))
    if part.empty:
        raise ValueError(f"No labeled rows in partition '{partition}'")
    scores = bundle["scorer"].score(design_matrix(part, bundle["features"]))
    report = mrr_report(part, scores)
    report.update(model=bundle["model"], partition=partition, publications=int(part[ENTRY_KEYS[0]].nunique()))

    # Error analysis: every entry whose true reference is not ranked first.
    rr = reciprocal_ranks(part, scores)
    top = rank_candidates(part, scores)
    truth = part[part["label"] == 1][ENTRY_KEYS + [CAND_COLUMN]].rename(columns={CAND_COLUMN: "true_ref"})
    errors = rr[rr["rank"].ne(1)].merge(top, on=ENTRY_KEYS).merge(truth, on=ENTRY_KEYS, how="left")

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    errors.to_csv(out / f"errors_{partition}.csv", index=False)
    (out / f"mrr_{partition}.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"[EVAL] {len(errors)} of {len(rr)} entries not ranked first -> {out / f'errors_{partition}.csv'}")
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=f"MRR@{TOP_K} evaluation.")
    parser.add_argument("--features", required=True)
    parser.add_argument("--splits", required=True)
    parser.add_argument("--model-file", default="models/matcher.joblib")
    parser.add_argument("--partition", default="test", choices=("train", "valid", "test"))
    parser.add_argument("--out-dir", default="results")
    args = parser.parse_args(argv)
    evaluate(args.features, args.splits, args.model_file, args.partition, args.out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
