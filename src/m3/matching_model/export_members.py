"""Audit `predictions.parquet` and build per-member 6-table Hugging Face dataset folders.

    python -m src.m3.matching_model.export_members
    python -m src.m3.matching_model.export_members \
        --predictions data/milestone3/predictions/predictions.parquet \
        --cleaned-dir data/milestone3/cleaned \
        --ownership data/input/milestone1/id_ownership.csv \
        --out-dir data/milestone3/predictions/by_member

For each team member listed in `id_ownership.csv`, writes a self-contained Hugging Face dataset
directory conforming to `matching.md`:

    <out-dir>/<member>/
    ├── README.md
    └── data/
        ├── papers/part-*.parquet
        ├── references/part-*.parquet
        ├── elements/part-*.parquet
        ├── hierarchy/part-*.parquet
        ├── bibtex/part-*.parquet
        └── predictions/part-*.parquet

Large tables (`elements`, `hierarchy`, etc.) are streamed batch-by-batch in PyArrow so memory
stays low on Colab Free while preserving exact Arrow schemas and `zstd` shard compression.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

try:
    from src.m3.paths import CLEANED_DIR, PREDICTIONS_DIR, PREDICTIONS_PATH, PROJECT_ROOT
except ImportError:
    from m3.paths import CLEANED_DIR, PREDICTIONS_DIR, PREDICTIONS_PATH, PROJECT_ROOT

from .common import PARTITIONS, _pub_key, pub_variants
from .predict import CAND_COLUMNS, COLUMNS, SCHEMA, to_arrow

DEFAULT_OWNERSHIP_PATH = PROJECT_ROOT / "data" / "input" / "milestone1" / "id_ownership.csv"
DEFAULT_MEMBER_DIR = PREDICTIONS_DIR / "by_member"
DEFAULT_SHARD_ROWS = 200_000
DEFAULT_BATCH_ROWS = 100_000
DEFAULT_COMPRESSION = "zstd"

CLEANED_TABLES = ("papers", "references", "elements", "hierarchy", "bibtex")
ALL_HF_TABLES = (*CLEANED_TABLES, "predictions")


class _ShardedParquetSink:
    """Stream PyArrow tables into `part-00000.parquet`, `part-00001.parquet`, ... at `shard_rows` rows/file."""

    def __init__(self, table_dir: Path, schema: pa.Schema, shard_rows: int = DEFAULT_SHARD_ROWS,
                 compression: str = DEFAULT_COMPRESSION) -> None:
        self.table_dir = table_dir
        self.schema = schema
        self.shard_rows = shard_rows
        self.compression = compression
        self.writer: pq.ParquetWriter | None = None
        self.part_idx = 0
        self.part_rows = 0
        self.total_rows = 0
        self.files_written = 0

        self.table_dir.mkdir(parents=True, exist_ok=True)
        for stale in self.table_dir.glob("part-*.parquet"):
            stale.unlink()

    def _open_next(self) -> None:
        out_path = self.table_dir / f"part-{self.part_idx:05d}.parquet"
        self.writer = pq.ParquetWriter(out_path, self.schema, compression=self.compression)
        self.part_idx += 1
        self.part_rows = 0
        self.files_written += 1

    def write(self, table: pa.Table) -> None:
        n = table.num_rows
        if n == 0:
            return
        if table.schema != self.schema:
            table = table.cast(self.schema)
        offset = 0
        while offset < n:
            if self.writer is None:
                self._open_next()
            space = self.shard_rows - self.part_rows
            take = min(space, n - offset)
            self.writer.write_table(table.slice(offset, take))
            self.part_rows += take
            self.total_rows += take
            offset += take
            if self.part_rows >= self.shard_rows:
                self.writer.close()
                self.writer = None

    def close(self) -> int:
        if self.writer is not None:
            self.writer.close()
            self.writer = None
        if self.files_written == 0:
            empty_path = self.table_dir / "part-00000.parquet"
            pq.write_table(self.schema.empty_table(), empty_path, compression=self.compression)
            self.files_written = 1
        return self.total_rows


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
    print(f"[AUDIT] {pred_path} -> {len(df):,} rows, {df['arxiv_id'].nunique():,} pubs (schema & integrity OK)", flush=True)
    print(summary.to_string(index=False), flush=True)
    return df, summary


def _load_ownership(ownership_path: Path) -> tuple[dict[str, str], dict[str, list[str]]]:
    """Return `(canonical_pub -> member, member -> sorted canonical pubs)`."""
    owners: dict[str, str] = {}
    with ownership_path.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            aid = (row.get("arxiv_id") or "").strip()
            member = (row.get("members") or row.get("member") or "").strip()
            if aid and member:
                owners[aid] = member
    if not owners:
        return {}, {}
    canonical_keys = _pub_key(pd.Series(list(owners.keys()), dtype=str)).tolist()
    pub_to_member = dict(zip(canonical_keys, owners.values()))
    member_to_pubs: dict[str, list[str]] = {}
    for pub, member in pub_to_member.items():
        member_to_pubs.setdefault(member, []).append(pub)
    for member in member_to_pubs:
        member_to_pubs[member].sort()
    return pub_to_member, dict(sorted(member_to_pubs.items()))


def _resolve_cleaned_table_files(cleaned_dir: Path, table_name: str) -> list[Path]:
    """Find source Parquet file(s) for a cleaned table under `<cleaned_dir>/data/<table>/` or `<table>_clean.parquet`."""
    sharded = sorted((cleaned_dir / "data" / table_name).glob("*.parquet"))
    if sharded:
        return sharded
    flat = cleaned_dir / f"{table_name}_clean.parquet"
    if flat.is_file():
        return [flat]
    return []


def _split_cleaned_table_streaming(
    table_name: str,
    src_files: list[Path],
    member_id_arrays: dict[str, pa.Array],
    out_dir: Path,
    shard_rows: int = DEFAULT_SHARD_ROWS,
    batch_rows: int = DEFAULT_BATCH_ROWS,
    compression: str = DEFAULT_COMPRESSION,
) -> dict[str, int]:
    """Stream a cleaned Parquet table and write filtered sharded Parquet files for every member."""
    schema = pq.read_schema(src_files[0])
    if "arxiv_id" not in schema.names:
        raise ValueError(f"Table '{table_name}' ({src_files[0]}) has no 'arxiv_id' column")

    sinks = {
        member: _ShardedParquetSink(out_dir / member / "data" / table_name, schema, shard_rows, compression)
        for member in member_id_arrays
    }
    try:
        for src in src_files:
            pf = pq.ParquetFile(src)
            for batch in pf.iter_batches(batch_size=batch_rows):
                tbl = pa.Table.from_batches([batch], schema=schema)
                col = tbl["arxiv_id"]
                for member, value_set in member_id_arrays.items():
                    mask = pc.is_in(col, value_set=value_set)
                    filtered = tbl.filter(mask)
                    if filtered.num_rows > 0:
                        sinks[member].write(filtered)
    finally:
        counts = {member: sink.close() for member, sink in sinks.items()}
    return counts


def _write_hf_readme(member_dir: Path, member: str, exported_tables: list[str], row_counts: dict[str, int]) -> None:
    """Write a Hugging Face dataset card (`README.md`) mapping all exported tables to `data/<table>/*.parquet`."""
    lines = ["---", "configs:"]
    for table_name in exported_tables:
        lines.extend([
            f"- config_name: {table_name}",
            "  data_files:",
            "  - split: train",
            f"    path: data/{table_name}/*.parquet",
        ])
    lines.extend([
        "---",
        "",
        f"# Milestone 3 Dataset — {member}",
        "",
        "Sharded Parquet dataset filtered to the assigned arXiv publication IDs for this team member.",
        "The Hugging Face `train` split in YAML configs is a storage split; ML partitions (`train` / `valid` / `test`) are stored in the `partition` column of `predictions`.",
        "",
        "| Table | Rows |",
        "| :--- | ---: |",
    ])
    for table_name in exported_tables:
        lines.append(f"| `{table_name}` | {row_counts.get(table_name, 0):,} |")
    lines.append("")
    (member_dir / "README.md").write_text("\n".join(lines), encoding="utf-8")


def export_by_member(
    df: pd.DataFrame,
    ownership_path: str | Path = DEFAULT_OWNERSHIP_PATH,
    out_dir: str | Path = DEFAULT_MEMBER_DIR,
    cleaned_dir: str | Path | None = CLEANED_DIR,
    shard_rows: int = DEFAULT_SHARD_ROWS,
    batch_rows: int = DEFAULT_BATCH_ROWS,
    compression: str = DEFAULT_COMPRESSION,
) -> pd.DataFrame | None:
    """Build per-member 6-table Hugging Face dataset folders (`README.md` + `data/<table>/part-*.parquet`)."""
    own_path = Path(ownership_path)
    if not own_path.is_file():
        print(f"[EXPORT] Ownership CSV not found ({own_path}); skipped per-member split.", flush=True)
        return None

    pub_to_member, member_to_pubs = _load_ownership(own_path)
    if not member_to_pubs:
        print(f"[EXPORT] Ownership CSV {own_path} has no valid rows; skipped per-member split.", flush=True)
        return None

    base = Path(out_dir)
    mapped = _pub_key(df["arxiv_id"]).map(pub_to_member)
    unmapped_pubs = int(df.loc[mapped.isna(), "arxiv_id"].nunique())
    if unmapped_pubs > 0:
        print(f"[EXPORT] Warning: {unmapped_pubs:,} publication(s) in predictions not listed in {own_path.name}", flush=True)

    members = list(member_to_pubs.keys())
    counts_by_member: dict[str, dict[str, int]] = {m: {} for m in members}
    metrics_by_member: dict[str, dict] = {}
    exported_tables: list[str] = []

    # 1. Stream & split the 5 cleaned tables (`papers`, `references`, `elements`, `hierarchy`, `bibtex`) if available.
    if cleaned_dir is not None and Path(cleaned_dir).is_dir():
        cdir = Path(cleaned_dir)
        member_id_arrays = {
            member: pa.array(pub_variants(pubs), type=pa.string())
            for member, pubs in member_to_pubs.items()
        }
        for table_name in CLEANED_TABLES:
            src_files = _resolve_cleaned_table_files(cdir, table_name)
            if not src_files:
                print(f"[EXPORT] Skipping '{table_name}': no Parquet files found under {cdir}", flush=True)
                continue
            print(f"[EXPORT] Splitting '{table_name}' ({len(src_files)} file(s)) across {len(members)} members...", flush=True)
            t_counts = _split_cleaned_table_streaming(
                table_name, src_files, member_id_arrays, base,
                shard_rows=shard_rows, batch_rows=batch_rows, compression=compression,
            )
            for member, n_rows in t_counts.items():
                counts_by_member[member][table_name] = n_rows
            exported_tables.append(table_name)
    else:
        print(f"[EXPORT] Cleaned directory not found ({cleaned_dir}); exporting 'predictions' table only.", flush=True)

    # 2. Split `predictions` per member into `data/predictions/part-*.parquet` preserving exact Arrow schema.
    grouped_preds = {
        str(member): sub.drop(columns="_member").reset_index(drop=True)
        for member, sub in df.assign(_member=mapped).dropna(subset=["_member"]).groupby("_member", sort=True)
    }
    for member in members:
        sub = grouped_preds.get(member, df.iloc[0:0].copy())
        sink = _ShardedParquetSink(base / member / "data" / "predictions", SCHEMA, shard_rows, compression)
        if not sub.empty:
            sink.write(to_arrow(sub))
        counts_by_member[member]["predictions"] = sink.close()
        metrics_by_member[member] = _compute_metrics(sub)
    exported_tables.append("predictions")

    # 3. Write Hugging Face dataset card README.md for each member.
    summary_rows = []
    for member in members:
        member_dir = base / member
        _write_hf_readme(member_dir, member, exported_tables, counts_by_member[member])
        m = metrics_by_member[member]
        row = {
            "member": member,
            "assigned_pubs": len(member_to_pubs[member]),
            **{t: counts_by_member[member].get(t, 0) for t in exported_tables},
            "pred_MRR@5": m["MRR@5"],
            "pred_Hit@1": m["Hit@1"],
            "folder": str(member_dir),
        }
        summary_rows.append(row)

    summary = pd.DataFrame(summary_rows)
    print(f"\n[EXPORT] Ready-to-upload Hugging Face folders ({len(exported_tables)} tables) -> {base}", flush=True)
    print(summary.to_string(index=False), flush=True)
    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Audit predictions.parquet and export per-member 6-table Hugging Face dataset folders."
    )
    parser.add_argument("--predictions", default=str(PREDICTIONS_PATH), help="path to merged predictions.parquet")
    parser.add_argument("--cleaned-dir", default=str(CLEANED_DIR),
                        help="path to Member 1 cleaned output directory containing data/{papers,references,elements,hierarchy,bibtex}/")
    parser.add_argument("--ownership", default=str(DEFAULT_OWNERSHIP_PATH), help="path to id_ownership.csv")
    parser.add_argument("--out-dir", default=str(DEFAULT_MEMBER_DIR), help="output directory for per-member HF folders")
    parser.add_argument("--shard-rows", type=int, default=DEFAULT_SHARD_ROWS,
                        help=f"max rows per Parquet shard (default: {DEFAULT_SHARD_ROWS})")
    parser.add_argument("--batch-rows", type=int, default=DEFAULT_BATCH_ROWS,
                        help=f"PyArrow read batch size for streaming large tables (default: {DEFAULT_BATCH_ROWS})")
    args = parser.parse_args(argv)

    df, _ = audit_predictions(args.predictions)
    export_by_member(
        df, args.ownership, args.out_dir, cleaned_dir=args.cleaned_dir,
        shard_rows=args.shard_rows, batch_rows=args.batch_rows,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
