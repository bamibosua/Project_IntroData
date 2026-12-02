"""Write the `predictions` table of Milestone 3 (one row per BibTeX entry of the train / valid / test publications).

    python -m matching_model.predict --features f.parquet --splits s.parquet --labels l.parquet \
        --bibtex bibtex_clean.parquet --model-file models/matcher.joblib [--out data/output/predictions.parquet]

Columns (matching.md): arxiv_id string non-null, partition string dictionary (train | valid | test), citation_key
string non-null, groundtruth_arxiv_id string nullable, cand_1 .. cand_5 string nullable.

Publications are scored a few hundred at a time (the real corpus has ~19M candidate rows). `--bibtex` makes entries
that have no candidate reference still get a row (null candidates), as the statement asks for every BibTeX entry.
`groundtruth_arxiv_id` comes from member 2's label table (null for `no_match` and for unlabeled entries).
"""

from __future__ import annotations

import argparse
from pathlib import Path

import joblib
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from .common import (ENTRY_KEYS, LABEL_COLUMN, PARTITIONS, TOP_K, _pub_key, attach_partition, design_matrix,
                     iter_feature_chunks, load_labels, load_splits, load_table, rank_candidates, save_table,
                     sorted_for_groups)
from .config import CAND_COLUMN, GROUNDTRUTH_COLUMN, LABEL_STATUS_COLUMN
from .train import add_data_arguments

CAND_COLUMNS = [f"cand_{i}" for i in range(1, TOP_K + 1)]
COLUMNS = ["arxiv_id", "partition", "citation_key", GROUNDTRUTH_COLUMN, *CAND_COLUMNS]
SCHEMA = pa.schema([
    pa.field("arxiv_id", pa.string(), nullable=False),
    pa.field("partition", pa.dictionary(pa.int8(), pa.string()), nullable=False),
    pa.field("citation_key", pa.string(), nullable=False),
    pa.field(GROUNDTRUTH_COLUMN, pa.string(), nullable=True),
    *(pa.field(c, pa.string(), nullable=True) for c in CAND_COLUMNS),
])


def build_predictions(features_path, splits_path, model_file, bibtex_path=None, labels_path=None,
                      chunk_pubs: int = 500, strict: bool = False) -> pd.DataFrame:
    bundle = joblib.load(model_file)
    splits = load_splits(splits_path)
    pubs = [p for name in PARTITIONS for p in splits[name]]
    partition_of = {_pub: name for name in PARTITIONS for _pub in _pub_key(pd.Series(splits[name], dtype=str))}
    labels = load_labels(labels_path) if labels_path else None

    tops, truths, seen_pubs = [], [], set()
    for df in iter_feature_chunks(features_path, pubs, chunk_pubs):
        df = attach_partition(df, splits)
        if df.empty:
            continue
        seen_pubs.update(_pub_key(df[ENTRY_KEYS[0]]).unique())
        df = sorted_for_groups(df)
        scores = bundle["scorer"].score(design_matrix(df, bundle["features"]))
        tops.append(rank_candidates(df, scores, TOP_K))
        if labels is None and LABEL_COLUMN in df.columns:  # truth carried by the features table itself
            true_rows = df[df[LABEL_COLUMN] == 1][ENTRY_KEYS + [CAND_COLUMN]]
            truths.append(true_rows.rename(columns={CAND_COLUMN: GROUNDTRUTH_COLUMN}))
    top = pd.concat(tops, ignore_index=True) if tops else pd.DataFrame(columns=[*ENTRY_KEYS, *CAND_COLUMNS])

    missing_pubs = sorted(set(partition_of) - seen_pubs)
    if missing_pubs:
        msg = (f"[WARN] {len(missing_pubs):,} of {len(partition_of):,} split publications had NO rows in "
               f"features.parquet (sample: {missing_pubs[:5]})")
        if strict:
            raise ValueError(msg.replace("[WARN] ", ""))
        print(msg)

    if bibtex_path is not None:  # every BibTeX entry of a split publication, also those without any candidate
        entries = load_table(bibtex_path, pubs=pubs, columns=ENTRY_KEYS)[ENTRY_KEYS]
    else:
        entries = top[ENTRY_KEYS]
    entries = entries.assign(_pub=_pub_key(entries[ENTRY_KEYS[0]])).drop_duplicates(["_pub", ENTRY_KEYS[1]])
    entries = entries[entries["_pub"].isin(partition_of)]
    entries["partition"] = entries["_pub"].map(partition_of)

    top = top.assign(_pub=_pub_key(top[ENTRY_KEYS[0]])).drop(columns=ENTRY_KEYS[0])
    if labels is not None:
        matched = labels[labels[LABEL_STATUS_COLUMN] == "matched"]
        truth = matched[["_pub", ENTRY_KEYS[1], GROUNDTRUTH_COLUMN]]
    elif truths:
        truth = pd.concat(truths, ignore_index=True)
        truth = truth.assign(_pub=_pub_key(truth[ENTRY_KEYS[0]]))[["_pub", ENTRY_KEYS[1], GROUNDTRUTH_COLUMN]]
    else:
        truth = pd.DataFrame(columns=["_pub", ENTRY_KEYS[1], GROUNDTRUTH_COLUMN])
    keys = ["_pub", ENTRY_KEYS[1]]
    out = (entries.merge(top, on=keys, how="left").merge(truth.drop_duplicates(keys), on=keys, how="left"))
    return out[COLUMNS].sort_values(["arxiv_id", "citation_key"]).reset_index(drop=True)


def to_arrow(table: pd.DataFrame) -> pa.Table:
    """Explicit schema: non-null ids, dictionary-encoded partition, nullable string candidates."""
    for column in ("arxiv_id", "partition", "citation_key"):
        if table[column].isna().any():
            raise ValueError(f"predictions column '{column}' must not contain nulls")
    arrays = []
    for field in SCHEMA:
        values = pa.array(table[field.name].astype(object).where(table[field.name].notna(), None), type=pa.string())
        arrays.append(values.dictionary_encode().cast(field.type) if pa.types.is_dictionary(field.type) else values)
    return pa.Table.from_arrays(arrays, schema=SCHEMA)


def save_predictions(table: pd.DataFrame, path: str | Path) -> None:
    path = Path(path)
    if path.suffix.lower() == ".parquet":
        path.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(to_arrow(table), path)
    else:
        save_table(table, path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Create the predictions table.")
    add_data_arguments(parser)
    parser.add_argument("--model-file", default="models/matcher.joblib")
    parser.add_argument("--bibtex", help="bibtex table (arxiv_id, citation_key) so that entries without any "
                                         "candidate reference still get a row")
    parser.add_argument("--chunk-pubs", type=int, default=500, help="publications scored per batch (memory)")
    parser.add_argument("--strict", action="store_true",
                        help="fail if any split publication has 0 rows in features.parquet")
    parser.add_argument("--out", default="data/output/predictions.parquet")
    args = parser.parse_args(argv)
    table = build_predictions(args.features, args.splits, args.model_file, args.bibtex, args.labels,
                              args.chunk_pubs, args.strict)
    save_predictions(table, args.out)
    counts = table["partition"].value_counts().to_dict()
    no_cand = int(table["cand_1"].isna().sum())
    print(f"[PREDICT] {len(table):,} entries {counts}; with groundtruth: {int(table[GROUNDTRUTH_COLUMN].notna().sum()):,}; "
          f"without candidates: {no_cand:,} -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
