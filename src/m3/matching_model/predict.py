"""Write the `predictions` table of Milestone 3 (one row per BibTeX entry of the train / valid / test publications).

    python -m src.m3.matching_model.predict [--features run_...] [--model-file data/milestone3/predictions/matcher.joblib] \
        [--out data/milestone3/predictions/predictions.parquet]

Columns (matching.md): arxiv_id string non-null, partition string dictionary (train | valid | test), citation_key
string non-null, groundtruth_arxiv_id string nullable, cand_1 .. cand_5 string nullable.

Publications are scored in batches (the full corpus has ~19M candidate rows). When `--features` is a V2 `run_*`
directory, `entry_index.parquet` supplies every split BibTeX entry (including 0-candidate and unlabeled entries)
and its `groundtruth_arxiv_id`; otherwise pass `--bibtex` and `--labels`.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import joblib
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

try:
    from src.m3.paths import BIBTEX_PATH, DEFAULT_PATHS, MODEL_PATH, PREDICTIONS_PATH
except ImportError:
    from m3.paths import BIBTEX_PATH, DEFAULT_PATHS, MODEL_PATH, PREDICTIONS_PATH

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


def build_predictions(features_path, splits_path, model_file=MODEL_PATH, bibtex_path=None, labels_path=None,
                      chunk_pubs: int = 500, strict: bool = False) -> pd.DataFrame:
    bundle = joblib.load(model_file)
    splits = load_splits(splits_path)
    pubs_by_part = {name: list(splits[name]) for name in PARTITIONS}
    all_pubs = [p for name in PARTITIONS for p in pubs_by_part[name]]
    partition_of = {_pub: name for name in PARTITIONS for _pub in _pub_key(pd.Series(pubs_by_part[name], dtype=str))}
    labels = load_labels(labels_path) if labels_path else None
    run_idx_path = Path(features_path) / "entry_index.parquet" if Path(features_path).is_dir() else None
    entry_index = pd.read_parquet(run_idx_path) if (run_idx_path is not None and run_idx_path.is_file()) else None

    tops, truths, seen_pubs = [], [], set()
    for df in iter_feature_chunks(features_path, pubs_by_part, chunk_pubs, required_features=bundle["features"]):
        df = attach_partition(df, splits)
        if df.empty:
            continue
        seen_pubs.update(_pub_key(df[ENTRY_KEYS[0]]).unique())
        df = sorted_for_groups(df)
        scores = bundle["scorer"].score(design_matrix(df, bundle["features"]))
        tops.append(rank_candidates(df, scores, TOP_K))
        if labels is None and entry_index is None and LABEL_COLUMN in df.columns:
            true_rows = df[df[LABEL_COLUMN].eq(1).fillna(False)][ENTRY_KEYS + [CAND_COLUMN]]
            truths.append(true_rows.rename(columns={CAND_COLUMN: GROUNDTRUTH_COLUMN}))
    top = pd.concat(tops, ignore_index=True) if tops else pd.DataFrame(columns=[*ENTRY_KEYS, *CAND_COLUMNS])

    # Check publication coverage (excluding publications that genuinely have 0 candidates in entry_index).
    zero_cand_pubs = set()
    if entry_index is not None and "candidate_count" in entry_index.columns:
        per_pub_cand = entry_index.assign(_pub=_pub_key(entry_index[ENTRY_KEYS[0]])).groupby("_pub")["candidate_count"].max()
        zero_cand_pubs = set(per_pub_cand[per_pub_cand == 0].index)
    missing_pubs = sorted(set(partition_of) - seen_pubs - zero_cand_pubs)
    if missing_pubs:
        msg = (f"[WARN] {len(missing_pubs):,} of {len(partition_of):,} split publications had NO rows in "
               f"features (sample: {missing_pubs[:5]})")
        if strict:
            raise ValueError(msg.replace("[WARN] ", ""))
        print(msg)

    if bibtex_path is not None:
        entries = load_table(bibtex_path, pubs=all_pubs, columns=ENTRY_KEYS)[ENTRY_KEYS]
    elif entry_index is not None:
        entries = entry_index[ENTRY_KEYS]
    else:
        entries = top[ENTRY_KEYS]
    entries = entries.assign(_pub=_pub_key(entries[ENTRY_KEYS[0]])).drop_duplicates(["_pub", ENTRY_KEYS[1]])
    entries = entries[entries["_pub"].isin(partition_of)]
    entries["partition"] = entries["_pub"].map(partition_of)

    top = top.assign(_pub=_pub_key(top[ENTRY_KEYS[0]])).drop(columns=ENTRY_KEYS[0])
    if labels is not None:
        matched = labels[labels[LABEL_STATUS_COLUMN] == "matched"]
        truth = matched[["_pub", ENTRY_KEYS[1], GROUNDTRUTH_COLUMN]]
    elif entry_index is not None and GROUNDTRUTH_COLUMN in entry_index.columns:
        matched = entry_index[entry_index[LABEL_STATUS_COLUMN] == "matched"] if LABEL_STATUS_COLUMN in entry_index.columns else entry_index
        truth = matched.assign(_pub=_pub_key(matched[ENTRY_KEYS[0]]))[["_pub", ENTRY_KEYS[1], GROUNDTRUTH_COLUMN]]
    elif truths:
        truth = pd.concat(truths, ignore_index=True)
        truth = truth.assign(_pub=_pub_key(truth[ENTRY_KEYS[0]]))[["_pub", ENTRY_KEYS[1], GROUNDTRUTH_COLUMN]]
    else:
        truth = pd.DataFrame(columns=["_pub", ENTRY_KEYS[1], GROUNDTRUTH_COLUMN])

    keys = ["_pub", ENTRY_KEYS[1]]
    out = entries.merge(top, on=keys, how="left").merge(truth.drop_duplicates(keys), on=keys, how="left")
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
    parser.add_argument("--model-file", default=str(MODEL_PATH))
    parser.add_argument("--bibtex", help=f"optional bibtex table (e.g. {BIBTEX_PATH}); "
                                         "V2 runs already supply entry_index.parquet")
    parser.add_argument("--chunk-pubs", type=int, default=500, help="publications scored per batch (memory)")
    parser.add_argument("--strict", action="store_true",
                        help="fail if any split publication with candidates has 0 rows in features")
    parser.add_argument("--out", default=str(PREDICTIONS_PATH))
    args = parser.parse_args(argv)
    features = args.features or DEFAULT_PATHS.feature_run()
    table = build_predictions(features, args.splits, args.model_file, args.bibtex, args.labels,
                              args.chunk_pubs, args.strict)
    save_predictions(table, args.out)
    counts = table["partition"].value_counts().to_dict()
    no_cand = int(table["cand_1"].isna().sum())
    print(f"[PREDICT] {len(table):,} entries {counts}; with groundtruth: {int(table[GROUNDTRUTH_COLUMN].notna().sum()):,}; "
          f"without candidates: {no_cand:,} -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
