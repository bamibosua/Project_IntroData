"""Audit `predictions.parquet` and split it by team member while preserving the exact Arrow schema.

    python -m src.m3.matching_model.export_members
    python -m src.m3.matching_model.export_members \
        --predictions data/milestone3/predictions/predictions.parquet \
        --ownership data/input/milestone1/id_ownership.csv \
        --out-dir data/milestone3/predictions/by_member
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

try:
    from src.m3.paths import PREDICTIONS_DIR, PREDICTIONS_PATH, PROJECT_ROOT
except ImportError:
    from m3.paths import PREDICTIONS_DIR, PREDICTIONS_PATH, PROJECT_ROOT

from .common import PARTITIONS, _pub_key
from .predict import CAND_COLUMNS, COLUMNS, SCHEMA, to_arrow

DEFAULT_OWNERSHIP_PATH = PROJECT_ROOT / "data" / "input" / "milestone1" / "id_ownership.csv"
DEFAULT_MEMBER_DIR = PREDICTIONS_DIR / "by_member"


def _compute_metrics(frame: pd.DataFrame) -> dict:
    matched = frame[frame["groundtruth_arxiv_id"].notna()]
    n_matched = len(matched)
    if n_matched > 0:
        rr = np.zeros(n_matched, dtype=np.float64)
        gt = matched["groundtruth_arxiv_id"]
        for k, col in enumerate(CAND_COLUMNS, start=1):
            rr[(matched[col] == gt) & (rr == 0.0)] = 1.0 / k
        mrr = round(float(rr.mean()), 6)
        hit1 = round(float((rr == 1.0).mean()), 6)
        hit5 = round(float((rr > 0.0).mean()), 6)
    else:
        mrr = hit1 = hit5 = None
    return {
        "pubs": int(frame["arxiv_id"].nunique()),
        "rows": int(len(frame)),
        "matched": int(n_matched),
        "null_gt": int(frame["groundtruth_arxiv_id"].isna().sum()),
        "no_cand": int(frame["cand_1"].isna().sum()),
        "MRR@5": mrr,
        "Hit@1": hit1,
        "Hit@5": hit5,
    }


def _count_intra_row_duplicate_candidates(df: pd.DataFrame) -> int:
    cands = df[CAND_COLUMNS].to_numpy(dtype=object)
    dup_rows = 0
    for row in cands:
        vals = [v for v in row if pd.notna(v)]
        if len(vals) != len(set(vals)):
            dup_rows += 1
    return dup_rows


def audit_predictions(predictions_path: str | Path = PREDICTIONS_PATH) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Validate schema, non-null keys, uniqueness, and per-partition MRR@5 / Hit@1 / Hit@5."""
    pred_path = Path(predictions_path)
    if not pred_path.is_file():
        raise FileNotFoundError(f"Predictions file not found: {pred_path}")

    schema = pq.read_schema(pred_path)
    if schema.names != COLUMNS:
        raise ValueError(f"Unexpected columns in {pred_path}: {schema.names} (expected {COLUMNS})")
    for expected in SCHEMA:
        actual = schema.field(expected.name)
        if actual.type != expected.type:
            raise ValueError(
                f"Schema mismatch on '{expected.name}': got {actual.type}, expected {expected.type}"
            )

    df = pd.read_parquet(pred_path)
    for col in ("arxiv_id", "partition", "citation_key"):
        n_null = int(df[col].isna().sum())
        if n_null > 0:
            raise ValueError(f"Column '{col}' has {n_null:,} null values")

    n_dup_keys = int(df.duplicated(["arxiv_id", "citation_key"]).sum())
    if n_dup_keys > 0:
        raise ValueError(f"Found {n_dup_keys:,} duplicate (arxiv_id, citation_key) rows")

    n_dup_cands = _count_intra_row_duplicate_candidates(df)
    if n_dup_cands > 0:
        raise ValueError(f"Found {n_dup_cands:,} rows with duplicate candidates across {CAND_COLUMNS}")

    rows = []
    for part in PARTITIONS:
        sub = df[df["partition"] == part]
        rows.append({"partition": part, **_compute_metrics(sub)})
    summary = pd.DataFrame(rows)
    print(f"[AUDIT] {pred_path} -> {len(df):,} rows, {df['arxiv_id'].nunique():,} pubs (schema & integrity OK)")
    print(summary.to_string(index=False))
    return df, summary


def export_by_member(
    df: pd.DataFrame,
    ownership_path: str | Path = DEFAULT_OWNERSHIP_PATH,
    out_dir: str | Path = DEFAULT_MEMBER_DIR,
) -> pd.DataFrame | None:
    """Split `predictions.parquet` into `<out_dir>/<member>/predictions.parquet` preserving Arrow schema."""
    own_path = Path(ownership_path)
    if not own_path.is_file():
        print(f"[EXPORT] Ownership CSV not found ({own_path}); skipped per-member split.")
        return None

    owners: dict[str, str] = {}
    with own_path.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            aid = (row.get("arxiv_id") or "").strip()
            member = (row.get("members") or row.get("member") or "").strip()
            if aid and member:
                owners[aid] = member
    if not owners:
        print(f"[EXPORT] Ownership CSV {own_path} has no valid rows; skipped per-member split.")
        return None

    owner_keys = dict(zip(_pub_key(pd.Series(list(owners.keys()), dtype=str)), owners.values()))
    mapped = _pub_key(df["arxiv_id"]).map(owner_keys)
    unmapped_pubs = int(df.loc[mapped.isna(), "arxiv_id"].nunique())
    if unmapped_pubs > 0:
        print(f"[EXPORT] Warning: {unmapped_pubs:,} publication(s) not listed in {own_path.name}")

    base = Path(out_dir)
    member_rows = []
    for member, sub in df.assign(_member=mapped).dropna(subset=["_member"]).groupby("_member", sort=True):
        clean = sub.drop(columns="_member").reset_index(drop=True)
        out_file = base / str(member) / "predictions.parquet"
        out_file.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(to_arrow(clean), out_file)
        metrics = _compute_metrics(clean)
        member_rows.append({"member": str(member), **metrics, "path": str(out_file)})

    summary = pd.DataFrame(member_rows)
    print(f"\n[EXPORT] Split {len(member_rows)} member files -> {base}")
    if not summary.empty:
        print(summary.to_string(index=False))
    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Audit predictions.parquet and export per-member Parquet files.")
    parser.add_argument("--predictions", default=str(PREDICTIONS_PATH), help="path to merged predictions.parquet")
    parser.add_argument("--ownership", default=str(DEFAULT_OWNERSHIP_PATH), help="path to id_ownership.csv")
    parser.add_argument("--out-dir", default=str(DEFAULT_MEMBER_DIR), help="output directory for per-member files")
    args = parser.parse_args(argv)

    df, _ = audit_predictions(args.predictions)
    export_by_member(df, args.ownership, args.out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
