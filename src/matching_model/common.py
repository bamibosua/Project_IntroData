"""Shared helpers of the matching model (Milestone 3, member 4): V2 feature loading, models, MRR@5, logging.

Supports both:
* Member 3's V2 `run_*` directory (containing `COMPLETE`, `entry_index.parquet`, and
  `features/{train,valid,test}_features.parquet` with `m3_feature_sets` metadata E1–E7 and pre-joined `label`), AND
* Standalone feature tables (`.parquet` / `.jsonl` / `.csv`), optionally joined at load time with member 2's
  `--labels` (`labeled_entries.parquet` or `manual_labels.parquet,auto_labels.parquet`).
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import random
import re
from typing import Any, Iterator

import numpy as np
import pandas as pd

from .config import (CAND_COLUMN, ENTRY_KEYS, GROUNDTRUTH_COLUMN, GROUP_COLUMNS, LABEL_COLUMN, LABEL_SOURCE_COLUMN,
                     LABEL_STATUS_COLUMN, MAX_AUTO_TRAIN_PUBS, META_COLUMNS, SOURCE_COLUMN, TOP_K)

try:
    from src.milestone3_feature_engineering.feature_engineering.feature_selection import (
        DEFAULT_FEATURE_SET, EPRINT_FEATURE_SET, FEATURE_SET_METADATA, TFIDF_COLUMN,
    )
except ImportError:  # invoked with cwd=src/ (`python -m matching_model.*`)
    from milestone3_feature_engineering.feature_engineering.feature_selection import (
        DEFAULT_FEATURE_SET, EPRINT_FEATURE_SET, FEATURE_SET_METADATA, TFIDF_COLUMN,
    )

PARTITIONS = ("train", "valid", "test")
FEATURE_SET_CHOICES = (*(f"E{i}" for i in range(1, 7)), EPRINT_FEATURE_SET)

# --------------------------------------------------------------------------------------------- data


def pub_variants(pubs) -> list[str]:
    """Each publication in both spellings (`2511.11709` and `2511-11709`) for parquet row-group filters."""
    out = set()
    for pub in pubs:
        pub = str(pub)
        out.add(pub)
        out.add(re.sub(r"^(\d{4})[.-](\d{4,5})", r"\1.\2", pub))
        out.add(re.sub(r"^(\d{4})[.-](\d{4,5})", r"\1-\2", pub))
    return sorted(out)


def _pub_key(series: pd.Series) -> pd.Series:
    """`2511-11709` (M2 folder name) and `2511.11709` (arXiv ID) are the same publication: compare them alike."""
    return series.astype(str).str.replace(r"^(\d{4})-(\d{4,5})", r"\1.\2", regex=True)


def _normalize_source(series: pd.Series) -> pd.Series:
    """Unify member 3's 'automatic' with member 2's 'auto'."""
    return series.replace({"automatic": "auto"})


def _slim(df: pd.DataFrame) -> pd.DataFrame:
    """float64 -> float32 (half the memory; nullable parquet columns often come back as float64)."""
    wide = [c for c in df.columns if df[c].dtype == np.float64 and c not in META_COLUMNS]
    return df.astype({c: np.float32 for c in wide}) if wide else df


def load_table(path: str | Path, pubs=None, columns: list[str] | None = None) -> pd.DataFrame:
    """Read a table. For parquet, `pubs` pushes an arxiv_id filter down so only those publications are read."""
    path = Path(path)
    suffix = path.suffix.lower()
    ids = {c: str for c in (*ENTRY_KEYS, CAND_COLUMN)}
    if suffix == ".parquet":
        filters = [(ENTRY_KEYS[0], "in", pub_variants(pubs))] if pubs is not None else None
        return pd.read_parquet(path, columns=columns, filters=filters)
    if suffix in (".jsonl", ".ndjson"):
        df = pd.read_json(path, lines=True, dtype=ids)
    elif suffix == ".csv":
        df = pd.read_csv(path, dtype={c: str for c in ids if c in pd.read_csv(path, nrows=0).columns})
    else:
        raise ValueError(f"Unsupported table format: {path} (use .parquet, .jsonl or .csv)")
    if columns is not None:
        df = df[[c for c in columns if c in df.columns]]
    if pubs is not None:
        df = df[_pub_key(df[ENTRY_KEYS[0]]).isin(set(_pub_key(pd.Series(list(pubs), dtype=str))))]
    return df.reset_index(drop=True)


def save_table(df: pd.DataFrame, path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    suffix = path.suffix.lower()
    if suffix == ".parquet":
        df.to_parquet(path, index=False)
    elif suffix in (".jsonl", ".ndjson"):
        df.to_json(path, orient="records", lines=True, force_ascii=False)
    elif suffix == ".csv":
        df.to_csv(path, index=False)
    else:
        raise ValueError(f"Unsupported table format: {path}")


def _parquet_feature_columns(path: Path, feature_set, required_features, legacy_names=None):
    """Resolve feature columns from Parquet `m3_feature_sets` metadata (E1–E7, default E6) or explicit list."""
    from pyarrow import parquet, types

    schema = parquet.read_schema(path)
    numeric = [
        field.name for field in schema if field.name not in META_COLUMNS and (
            types.is_integer(field.type) or types.is_floating(field.type) or types.is_boolean(field.type)
        )
    ]
    raw_sets = (schema.metadata or {}).get(FEATURE_SET_METADATA)
    if required_features is not None:
        names = list(required_features)
    elif raw_sets is not None:
        sets = json.loads(raw_sets)
        selected = feature_set or DEFAULT_FEATURE_SET
        if selected not in sets:
            if selected == EPRINT_FEATURE_SET:
                raise ValueError(
                    f"Feature set {selected} is missing in {path}. "
                    "Regenerate features from cleaned BibTeX with eprint and archiveprefix."
                )
            raise ValueError(f"Unknown feature set {selected} in {path}")
        names = sets[selected]
    else:
        if feature_set not in (None, "E1"):
            raise ValueError(f"Feature set {feature_set} requires a V2 feature export: {path}")
        names = legacy_names if legacy_names is not None else [name for name in numeric if name != TFIDF_COLUMN]

    if (not isinstance(names, list) or not names
            or any(not isinstance(name, str) or name not in numeric for name in names)
            or len(set(names)) != len(names)):
        raise ValueError(f"Invalid or missing model feature columns in {path}: {names}")
    return names, schema.names


def _resolve_features_dir(run_path: Path) -> tuple[Path, list[str] | None]:
    if not (run_path / "COMPLETE").is_file():
        raise ValueError(f"Feature run is incomplete (missing COMPLETE marker): {run_path}")
    features_dir = run_path / "features"
    if features_dir.is_dir():
        return features_dir, None
    legacy_cols = run_path / "feature_columns.json"
    legacy_names = json.loads(legacy_cols.read_text(encoding="utf-8")) if legacy_cols.is_file() else None
    return run_path, legacy_names


def load_feature_data(path: str | Path, partitions=PARTITIONS,
                      *, feature_set=None, required_features=None, pubs=None) -> pd.DataFrame:
    """Load one V2 feature experiment (E1–E7, default E6) or the exact columns of a previously fitted model.

    Accepts a completed member 3 `run_*` directory OR a single `.parquet` / `.csv` / `.jsonl` table.
    """
    path = Path(path)
    shared = [*ENTRY_KEYS, CAND_COLUMN, LABEL_COLUMN, "partition", LABEL_SOURCE_COLUMN]
    filters = [(ENTRY_KEYS[0], "in", pub_variants(pubs))] if pubs is not None else None

    if not path.is_dir():
        if path.suffix.lower() != ".parquet":
            if feature_set is not None:
                raise ValueError("Named feature sets require a Parquet export")
            return _slim(load_table(path, pubs=pubs))
        names, available = _parquet_feature_columns(path, feature_set, required_features)
        columns = [name for name in shared if name in available] + names
        if SOURCE_COLUMN in available:
            columns.append(SOURCE_COLUMN)
        return _slim(pd.read_parquet(path, columns=columns, filters=filters))

    features_dir, legacy_names = _resolve_features_dir(path)
    frames = []
    expected = None
    for partition in partitions:
        table_path = features_dir / f"{partition}_features.parquet"
        names, available = _parquet_feature_columns(table_path, feature_set, required_features, legacy_names)
        if expected is not None and names != expected:
            raise ValueError(f"Inconsistent model feature columns in {table_path}")
        expected = names
        cols = [name for name in shared if name in available] + names
        if SOURCE_COLUMN in available:
            cols.append(SOURCE_COLUMN)
        frame = pd.read_parquet(table_path, columns=cols, filters=filters)
        if "partition" in frame.columns and not frame.empty and not frame["partition"].eq(partition).fillna(False).all():
            raise ValueError(f"Unexpected split in {table_path}")
        frames.append(_slim(frame))
    return frames[0] if len(frames) == 1 else pd.concat(frames, ignore_index=True)


def iter_feature_chunks(features_path: str | Path, pubs_by_partition: dict[str, list[str]],
                        chunk: int = 500, *, required_features=None) -> Iterator[pd.DataFrame]:
    """Stream feature rows in publication batches from a V2 `run_*` directory or a single feature file."""
    path = Path(features_path)
    if path.is_dir():
        for partition, pubs in pubs_by_partition.items():
            for start in range(0, len(pubs), chunk):
                yield load_feature_data(path, (partition,), required_features=required_features,
                                        pubs=pubs[start:start + chunk])
        return

    all_pubs = [p for pubs in pubs_by_partition.values() for p in pubs]
    if path.suffix.lower() == ".parquet":
        for start in range(0, len(all_pubs), chunk):
            yield load_feature_data(path, required_features=required_features, pubs=all_pubs[start:start + chunk])
        return

    whole = load_feature_data(path, required_features=required_features)
    key = _pub_key(whole[ENTRY_KEYS[0]])
    wanted = list(_pub_key(pd.Series(all_pubs, dtype=str)))
    for start in range(0, len(wanted), chunk):
        yield whole[key.isin(set(wanted[start:start + chunk]))].reset_index(drop=True)


def load_splits(path: str | Path) -> dict[str, list[str]]:
    """Load splits from member 2's `publication_splits.parquet`/`.csv` OR a `{train, valid, test}` JSON."""
    path = Path(path)
    if path.suffix.lower() in (".parquet", ".csv", ".jsonl", ".ndjson"):
        table = load_table(path)
        for col in (ENTRY_KEYS[0], "partition"):
            if col not in table.columns:
                raise ValueError(f"Split table {path} must have column '{col}'")
        if table[ENTRY_KEYS[0]].duplicated().any():
            raise ValueError(f"Split table {path} lists a publication more than once")
        splits: dict[str, list[str]] = {}
        for name in PARTITIONS:
            pubs = table.loc[table["partition"] == name, ENTRY_KEYS[0]].dropna().astype(str).tolist()
            if not pubs:
                raise ValueError(f"Split table {path} has no publications for '{name}'")
            splits[name] = pubs
        if LABEL_SOURCE_COLUMN in table.columns:
            norm_source = _normalize_source(table[LABEL_SOURCE_COLUMN])
            for src_name in ("manual", "auto"):
                splits[src_name] = table.loc[norm_source == src_name, ENTRY_KEYS[0]].dropna().astype(str).tolist()
        return splits

    splits = json.loads(path.read_text(encoding="utf-8"))
    for name in PARTITIONS:
        if name not in splits or not splits[name]:
            raise ValueError(f"Split file must list publications for '{name}'")
    overlap = (set(splits["train"]) & set(splits["valid"])) | (set(splits["train"]) & set(splits["test"])) \
        | (set(splits["valid"]) & set(splits["test"]))
    if overlap:
        raise ValueError(f"Publications appear in more than one split: {sorted(overlap)[:5]}")
    return splits


def select_publications(splits: dict[str, list[str]], partitions=PARTITIONS,
                        max_auto_train: int | None = MAX_AUTO_TRAIN_PUBS, seed: int = 42) -> dict[str, list[str]]:
    """Publications to read per partition. All manual publications are kept; the (huge) auto part of `train`
    may be down-sampled to `max_auto_train` publications (seeded). valid / test are never sampled."""
    chosen = {}
    for name in partitions:
        pubs = list(splits.get(name, []))
        if name == "train" and max_auto_train and max_auto_train > 0:
            auto = set(splits.get("auto", []))
            auto_pubs = sorted(p for p in pubs if p in auto)
            if len(auto_pubs) > max_auto_train:
                keep = set(random.Random(seed).sample(auto_pubs, max_auto_train))
                pubs = [p for p in pubs if p not in auto or p in keep]
                print(f"[DATA] train: {len(keep):,} of {len(auto_pubs):,} auto publications sampled "
                      f"(seed {seed}) + all {len(pubs) - len(keep):,} others; --max-auto-pubs 0 uses everything")
        chosen[name] = pubs
    return chosen


def load_labels(paths) -> pd.DataFrame:
    """Member 2's labels: one file or several (comma separated / list). Earlier files win on duplicate entries."""
    if isinstance(paths, (str, Path)):
        paths = [p for p in str(paths).split(",") if p.strip()]
    frames = []
    for path in paths:
        table = load_table(str(path).strip())
        need = [*ENTRY_KEYS, LABEL_STATUS_COLUMN, GROUNDTRUTH_COLUMN]
        missing = [c for c in need if c not in table.columns]
        if missing:
            raise ValueError(f"Label table {path} is missing columns {missing}")
        if LABEL_SOURCE_COLUMN not in table.columns:
            name = Path(str(path)).name.lower()
            table[LABEL_SOURCE_COLUMN] = "manual" if "manual" in name else "auto" if "auto" in name else None
        frames.append(table[[*need, LABEL_SOURCE_COLUMN]])
    labels = pd.concat(frames, ignore_index=True)
    bad = set(labels[LABEL_STATUS_COLUMN].dropna().unique()) - {"matched", "no_match"}
    if bad or labels[LABEL_STATUS_COLUMN].isna().any():
        raise ValueError(f"label_status must be 'matched' or 'no_match', found {sorted(map(str, bad))}")
    labels["_pub"] = _pub_key(labels[ENTRY_KEYS[0]])
    return labels.drop_duplicates(["_pub", ENTRY_KEYS[1]], keep="first").reset_index(drop=True)


def attach_labels(df: pd.DataFrame, labels: pd.DataFrame) -> pd.DataFrame:
    """Add `label` to every candidate row: 1 = true reference, 0 = other candidate of a labeled entry, NaN = unlabeled."""
    drop = [c for c in (LABEL_COLUMN, LABEL_STATUS_COLUMN, GROUNDTRUTH_COLUMN, LABEL_SOURCE_COLUMN) if c in df.columns]
    df = df.drop(columns=drop)
    df["_pub"] = _pub_key(df[ENTRY_KEYS[0]])
    side = labels[["_pub", ENTRY_KEYS[1], LABEL_STATUS_COLUMN, GROUNDTRUTH_COLUMN, LABEL_SOURCE_COLUMN]]
    df = df.merge(side, on=["_pub", ENTRY_KEYS[1]], how="left")
    is_labeled = df[LABEL_STATUS_COLUMN].notna()
    is_true = (df[LABEL_STATUS_COLUMN] == "matched") & (df[CAND_COLUMN] == df[GROUNDTRUTH_COLUMN])
    df[LABEL_COLUMN] = np.where(is_labeled, is_true.astype("float32"), np.nan).astype("float32")
    matched_rows = df[df[LABEL_STATUS_COLUMN] == "matched"]
    if not matched_rows.empty:
        found_pos = matched_rows.groupby(["_pub", ENTRY_KEYS[1]], sort=False)[LABEL_COLUMN].max()
        lost = int((found_pos < 1).sum())
        if lost:
            print(f"[WARN] {lost:,} matched labeled entries did not find their groundtruth_arxiv_id among candidates")
    return df.drop(columns=["_pub", LABEL_STATUS_COLUMN, GROUNDTRUTH_COLUMN])


def attach_partition(df: pd.DataFrame, splits: dict[str, list[str]]) -> pd.DataFrame:
    """Add `partition` (train/valid/test) and normalize `source` (manual/auto); drop unsplit publications."""
    key = _pub_key(df[ENTRY_KEYS[0]])
    part = {_pub: name for name in PARTITIONS for _pub in _pub_key(pd.Series(splits.get(name, []), dtype=str))}
    df = df.copy()
    df["partition"] = key.map(part)
    keep = df["partition"].notna()
    df, key = df[keep].reset_index(drop=True), key[keep].reset_index(drop=True)
    if SOURCE_COLUMN not in df.columns:
        src = {_pub: name for name in ("manual", "auto")
               for _pub in _pub_key(pd.Series(splits.get(name, []), dtype=str))}
        from_split = key.map(src)
        if LABEL_SOURCE_COLUMN in df.columns:
            df[SOURCE_COLUMN] = _normalize_source(df[LABEL_SOURCE_COLUMN]).fillna(from_split).fillna("unknown")
        else:
            df[SOURCE_COLUMN] = from_split.fillna("unknown")
    else:
        df[SOURCE_COLUMN] = _normalize_source(df[SOURCE_COLUMN])
    return df.drop(columns=[LABEL_SOURCE_COLUMN], errors="ignore")


def no_candidate_labels(path: str | Path, partition: str, splits: dict[str, list[str]]) -> pd.DataFrame | None:
    """Labeled entries with 0 candidates from member 3's `entry_index.parquet` (compatibility helper)."""
    path = Path(path)
    idx_path = path / "entry_index.parquet"
    if not path.is_dir() or not idx_path.is_file():
        return None
    entries = pd.read_parquet(
        idx_path,
        columns=[*ENTRY_KEYS, "partition", LABEL_SOURCE_COLUMN, LABEL_STATUS_COLUMN, "candidate_count"],
        filters=[("partition", "=", partition), ("candidate_count", "=", 0)],
    )
    entries = attach_partition(entries, splits)
    labeled_empty = entries[LABEL_STATUS_COLUMN].isin(["matched", "no_match"])
    return entries.loc[labeled_empty, [*ENTRY_KEYS, SOURCE_COLUMN]].reset_index(drop=True)


def expected_labeled_entries(splits: dict[str, list[str]], labels: pd.DataFrame | None,
                             partition: str, features_path: str | Path | None = None) -> pd.DataFrame | None:
    """All labeled entries belonging to `partition` (exact |Q|), from `--labels` or V2 `entry_index.parquet`."""
    if labels is not None:
        pubs = set(_pub_key(pd.Series(splits.get(partition, []), dtype=str)))
        sub = labels[labels["_pub"].isin(pubs)].copy()
        if sub.empty:
            return pd.DataFrame(columns=[*ENTRY_KEYS, "_pub", SOURCE_COLUMN, "has_truth", GROUNDTRUTH_COLUMN,
                                         "zero_candidates"])
        src_map = {_pub: name for name in ("manual", "auto")
                   for _pub in _pub_key(pd.Series(splits.get(name, []), dtype=str))}
        sub[SOURCE_COLUMN] = _normalize_source(sub[LABEL_SOURCE_COLUMN]).fillna(sub["_pub"].map(src_map)).fillna("unknown")
        sub["has_truth"] = sub[LABEL_STATUS_COLUMN] == "matched"
        sub["zero_candidates"] = False
        return sub[[*ENTRY_KEYS, "_pub", SOURCE_COLUMN, "has_truth", GROUNDTRUTH_COLUMN,
                    "zero_candidates"]].reset_index(drop=True)

    if features_path is not None:
        idx_path = Path(features_path) / "entry_index.parquet"
        if Path(features_path).is_dir() and idx_path.is_file():
            cols = [*ENTRY_KEYS, "partition", LABEL_SOURCE_COLUMN, LABEL_STATUS_COLUMN, GROUNDTRUTH_COLUMN,
                    "candidate_count"]
            entries = pd.read_parquet(idx_path, columns=cols, filters=[("partition", "=", partition)])
            entries = attach_partition(entries, splits)
            entries = entries[entries[LABEL_STATUS_COLUMN].isin(["matched", "no_match"])].copy()
            entries["_pub"] = _pub_key(entries[ENTRY_KEYS[0]])
            entries["has_truth"] = entries[LABEL_STATUS_COLUMN] == "matched"
            entries["zero_candidates"] = entries["candidate_count"].fillna(0).eq(0)
            return entries[[*ENTRY_KEYS, "_pub", SOURCE_COLUMN, "has_truth", GROUNDTRUTH_COLUMN,
                            "zero_candidates"]].reset_index(drop=True)
    return None


def check_coverage(df: pd.DataFrame, splits: dict[str, list[str]], labels: pd.DataFrame | None,
                   partition: str, strict: bool = False, features_path: str | Path | None = None) -> pd.DataFrame | None:
    """Verify `features` covers every split publication and labeled entry with candidates; return exact |Q| table."""
    expected_pubs = set(_pub_key(pd.Series(splits.get(partition, []), dtype=str)))
    part_df = df[df["partition"] == partition]
    actual_pubs = set(_pub_key(part_df[ENTRY_KEYS[0]])) if not part_df.empty else set()
    expected = expected_labeled_entries(splits, labels, partition, features_path)

    # Publications whose entries genuinely have candidate_count == 0 in entry_index.parquet are valid (scored 0 in |Q|).
    zero_cand_pubs = set()
    zero_cand_entries = 0
    unexpected_missing_entries = 0
    if expected is not None and not expected.empty:
        zero_cand_entries = int(expected["zero_candidates"].sum())
        if zero_cand_entries:
            per_pub_all_zero = expected.groupby("_pub")["zero_candidates"].all()
            zero_cand_pubs = set(per_pub_all_zero[per_pub_all_zero].index)
        present_keys = set(zip(_pub_key(part_df[ENTRY_KEYS[0]]), part_df[ENTRY_KEYS[1]])) if not part_df.empty else set()
        need_rows = expected[~expected["zero_candidates"]]
        present_mask = [k in present_keys for k in zip(need_rows["_pub"], need_rows[ENTRY_KEYS[1]])]
        unexpected_missing_entries = int(len(need_rows) - sum(present_mask))

    if zero_cand_entries:
        zero_matched = int((expected["zero_candidates"] & expected["has_truth"]).sum())
        print(f"[INFO] Partition '{partition}': {zero_cand_entries:,} labeled entries have 0 candidates "
              f"({zero_matched:,} matched -> scored 0 in |Q|; {zero_cand_entries - zero_matched:,} no_match -> excluded from |Q|)")

    missing_pubs = sorted(expected_pubs - actual_pubs - zero_cand_pubs)
    if missing_pubs or unexpected_missing_entries:
        msg = (f"[WARN] Partition '{partition}' is incomplete in features: "
               f"{len(actual_pubs)}/{len(expected_pubs - zero_cand_pubs)} candidate-bearing publications present"
               + (f", {unexpected_missing_entries}/{len(expected)} labeled entries unexpectedly missing"
                  if expected is not None else "")
               + (f"; sample missing pubs={missing_pubs[:5]}" if missing_pubs else ""))
        if strict:
            raise ValueError(msg.replace("[WARN] ", ""))
        print(msg)
    return expected


def load_dataset(features_path, splits_path, labels_path=None, partitions=PARTITIONS,
                 max_auto_train: int | None = MAX_AUTO_TRAIN_PUBS, seed: int = 42,
                 *, feature_set=None, required_features=None) -> pd.DataFrame:
    """Load features for the requested partitions (V2 `run_*` dir or single file) with label, partition, source."""
    splits = load_splits(splits_path)
    chosen = select_publications(splits, partitions, max_auto_train, seed)
    sub = {**{k: v for k, v in splits.items() if k in ("manual", "auto")}, **chosen}

    if Path(features_path).is_dir():
        # Skip Parquet row-group filtering when reading an entire V2 split file (avoids hashing 32k pub strings).
        frames = []
        for part in partitions:
            full_split = len(chosen[part]) == len(splits.get(part, []))
            frames.append(load_feature_data(
                features_path, partitions=(part,), feature_set=feature_set,
                required_features=required_features, pubs=None if full_split else chosen[part],
            ))
        df = frames[0] if len(frames) == 1 else pd.concat(frames, ignore_index=True)
    else:
        pubs = [p for plist in chosen.values() for p in plist]
        df = load_feature_data(features_path, partitions=partitions, feature_set=feature_set,
                               required_features=required_features, pubs=pubs)

    if labels_path:
        df = attach_labels(df, load_labels(labels_path))
    elif LABEL_COLUMN not in df.columns:
        raise ValueError("The features table has no `label` column: pass --labels (member 2's labeled_entries.parquet "
                         "or manual_labels.parquet,auto_labels.parquet)")
    df = attach_partition(df, sub)
    print(f"[DATA] {len(df):,} candidate rows, {df[ENTRY_KEYS[0]].nunique():,} publications "
          f"{df['partition'].value_counts().to_dict()}")
    return df


def feature_columns(df: pd.DataFrame, exclude: tuple[str, ...] | list[str] = ()) -> list[str]:
    """Every numeric column that is not an identifier / label / bookkeeping column (minus `exclude`)."""
    cols = [c for c in df.columns
            if c not in META_COLUMNS and c not in set(exclude) and pd.api.types.is_numeric_dtype(df[c])]
    if not cols:
        raise ValueError("No numeric feature columns found in the features table")
    return cols


def design_matrix(df: pd.DataFrame, features: list[str]) -> np.ndarray:
    """Feature matrix with NaN preserved in float32: member 3 writes null for 'no evidence', which is NOT 0
    (e.g. `year_abs_diff == 0` means exact year match; `title_similarity_rank == 0` would beat rank 1!)."""
    return df[features].astype(np.float32).to_numpy()


def labeled(df: pd.DataFrame) -> pd.DataFrame:
    """Rows of labeled entries only (an entry is labeled when ANY of its rows has a label)."""
    has = df[LABEL_COLUMN].notna().groupby([df[k] for k in ENTRY_KEYS]).transform("any")
    out = df[has].copy()
    out[LABEL_COLUMN] = out[LABEL_COLUMN].fillna(0).astype(int)
    return out


def sorted_for_groups(df: pd.DataFrame) -> pd.DataFrame:
    """Rows of one entry must be contiguous (ranking models need group sizes)."""
    return df.sort_values(ENTRY_KEYS + [CAND_COLUMN], kind="stable").reset_index(drop=True)


def group_sizes(df: pd.DataFrame) -> list[int]:
    return df.groupby(ENTRY_KEYS, sort=False).size().tolist()


# ------------------------------------------------------------------------------------------- models


class Scorer:
    """Uniform wrapper: fit(X, y, groups) then score(X) -> higher means more likely the true reference."""

    def __init__(self, name: str, params: dict[str, Any] | None = None, seed: int = 42):
        self.name, self.params, self.seed = name, dict(params or {}), seed
        self.model = self._build()

    def _build(self):
        name, p, seed = self.name, self.params, self.seed
        if name == "logreg":  # no native NaN support: median-impute (fitted on train, inside pipeline)
            from sklearn.impute import SimpleImputer
            from sklearn.linear_model import LogisticRegression
            from sklearn.pipeline import make_pipeline
            from sklearn.preprocessing import StandardScaler
            return make_pipeline(SimpleImputer(strategy="median", keep_empty_features=True), StandardScaler(),
                                 LogisticRegression(max_iter=1000, class_weight="balanced", random_state=seed, **p))
        if name == "hgb":  # sklearn gradient boosting: native NaN splits, no extra dependency, strong default
            from sklearn.ensemble import HistGradientBoostingClassifier
            return HistGradientBoostingClassifier(random_state=seed, **p)
        if name in ("lgbm", "lgbm_ranker"):
            try:
                import lightgbm as lgb
            except ImportError as exc:
                raise ImportError("pip install lightgbm to use lgbm / lgbm_ranker") from exc
            if name == "lgbm":
                return lgb.LGBMClassifier(random_state=seed, verbose=-1, **p)
            return lgb.LGBMRanker(random_state=seed, verbose=-1, **p)
        if name in ("xgb", "xgb_ranker"):
            try:
                import xgboost as xgb
            except ImportError as exc:
                raise ImportError("pip install xgboost to use xgb / xgb_ranker") from exc
            if name == "xgb":
                return xgb.XGBClassifier(random_state=seed, **p)
            return xgb.XGBRanker(random_state=seed, objective="rank:pairwise", **p)
        raise ValueError(f"Unknown model '{name}'. Choose from {sorted(MODEL_NAMES)}")

    @property
    def is_ranker(self) -> bool:
        return self.name.endswith("_ranker")

    def fit(self, X: np.ndarray, y: np.ndarray, groups: list[int] | None = None) -> "Scorer":
        if self.is_ranker:
            if groups is None:
                raise ValueError("Ranking models need group sizes")
            self.model.fit(X, y, group=groups)
        else:
            self.model.fit(X, y)
        return self

    def score(self, X: np.ndarray) -> np.ndarray:
        if self.is_ranker:
            return self.model.predict(X)
        return self.model.predict_proba(X)[:, 1]


MODEL_NAMES = ("logreg", "hgb", "lgbm", "lgbm_ranker", "xgb", "xgb_ranker")


def available_models() -> list[str]:
    """Models whose library is installed here (so a comparison run never crashes on a missing package)."""
    ok = []
    for name in MODEL_NAMES:
        try:
            Scorer(name)
            ok.append(name)
        except ImportError:
            pass
    return ok


# ---------------------------------------------------------------------------------------- metrics


def rank_candidates(df: pd.DataFrame, scores: np.ndarray, k: int = TOP_K) -> pd.DataFrame:
    """Top-k candidates of every entry: columns arxiv_id, citation_key, cand_1..cand_k (best first)."""
    ranked = df[ENTRY_KEYS + [CAND_COLUMN]].copy()
    ranked["_score"] = scores
    ranked = ranked.sort_values(ENTRY_KEYS + ["_score"], ascending=[True, True, False], kind="stable")
    ranked["_rank"] = ranked.groupby(ENTRY_KEYS).cumcount() + 1
    top = ranked[ranked["_rank"] <= k]
    wide = top.pivot(index=ENTRY_KEYS, columns="_rank", values=CAND_COLUMN)
    wide = wide.reindex(columns=range(1, k + 1))
    wide.columns = [f"cand_{i}" for i in wide.columns]
    return wide.reset_index()


def reciprocal_ranks(df: pd.DataFrame, scores: np.ndarray, k: int = TOP_K,
                     expected_entries: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per labeled entry: 1/rank of true reference inside top k (0 when absent or outside top k)."""
    work = df[ENTRY_KEYS + [CAND_COLUMN, LABEL_COLUMN, SOURCE_COLUMN]].copy()
    work["_score"] = scores
    work = work.sort_values(ENTRY_KEYS + ["_score"], ascending=[True, True, False], kind="stable")
    work["_rank"] = work.groupby(ENTRY_KEYS, sort=False).cumcount() + 1

    base = work.drop_duplicates(ENTRY_KEYS, keep="first")[ENTRY_KEYS + [SOURCE_COLUMN]].reset_index(drop=True)
    truth_rank = (work.loc[work[LABEL_COLUMN].eq(1).fillna(False)]
                  .groupby(ENTRY_KEYS, sort=False)["_rank"].min().rename("rank").reset_index())
    out = base.merge(truth_rank, on=ENTRY_KEYS, how="left")
    out["has_truth"] = out["rank"].notna()
    out["rr"] = np.where(out["has_truth"] & (out["rank"] <= k), 1.0 / out["rank"].astype(float), 0.0)
    out["missing_candidates"] = False

    if expected_entries is not None and not expected_entries.empty:
        # Preserve has_truth=True even if a matched entry's groundtruth was absent from candidates (rr=0.0).
        exp_truth_keys = set(zip(
            expected_entries.loc[expected_entries["has_truth"], "_pub"],
            expected_entries.loc[expected_entries["has_truth"], ENTRY_KEYS[1]],
        ))
        if exp_truth_keys:
            out_keys = zip(_pub_key(out[ENTRY_KEYS[0]]), out[ENTRY_KEYS[1]])
            out["has_truth"] = out["has_truth"] | np.fromiter(
                (key in exp_truth_keys for key in out_keys), dtype=bool, count=len(out)
            )

        seen = set(zip(_pub_key(out[ENTRY_KEYS[0]]), out[ENTRY_KEYS[1]]))
        missing_mask = [key not in seen for key in zip(expected_entries["_pub"], expected_entries[ENTRY_KEYS[1]])]
        if any(missing_mask):
            miss = expected_entries.loc[missing_mask, [*ENTRY_KEYS, SOURCE_COLUMN, "has_truth"]].copy()
            miss["rank"] = np.nan
            miss["rr"] = 0.0
            miss["missing_candidates"] = True
            out = pd.concat([out, miss], ignore_index=True)
    return out[[*ENTRY_KEYS, SOURCE_COLUMN, "has_truth", "rank", "rr", "missing_candidates"]]


def mrr_report(df: pd.DataFrame, scores: np.ndarray, k: int = TOP_K,
               expected_entries: pd.DataFrame | None = None) -> dict[str, Any]:
    """Official MRR@k: |Q| counts matched entries only (per instructor Q&A; no_match entries are excluded from |Q|)."""
    rr = reciprocal_ranks(df, scores, k, expected_entries)
    if rr.empty:
        return {"entries": 0, "entries_total_labeled": 0, f"MRR@{k}": None}
    with_truth = rr[rr["has_truth"]]
    report: dict[str, Any] = {
        "entries": int(len(with_truth)),
        "entries_total_labeled": int(len(rr)),
        "entries_no_match": int(len(rr) - len(with_truth)),
        "entries_missing_from_features": int(with_truth["missing_candidates"].sum()),
        f"MRR@{k}": float(with_truth["rr"].mean()) if len(with_truth) else None,
        "hit@1": float((with_truth["rank"] == 1).mean()) if len(with_truth) else None,
        f"hit@{k}": float((with_truth["rank"] <= k).mean()) if len(with_truth) else None,
        f"MRR@{k}_including_no_match": float(rr["rr"].mean()),
    }
    for name, part in rr.groupby(SOURCE_COLUMN):
        p_truth = part[part["has_truth"]]
        report[f"MRR@{k}_{name}"] = float(p_truth["rr"].mean()) if len(p_truth) else None
        report[f"hit@1_{name}"] = float((p_truth["rank"] == 1).mean()) if len(p_truth) else None
        report[f"entries_{name}"] = int(len(p_truth))
        report[f"entries_total_{name}"] = int(len(part))
        report[f"MRR@{k}_including_no_match_{name}"] = float(part["rr"].mean())
    return report


def fit_on_partition(df: pd.DataFrame, name: str, params: dict[str, Any] | None, features: list[str],
                     partition: str = "train", seed: int = 42) -> Scorer:
    part = sorted_for_groups(labeled(df[df["partition"] == partition]))
    if part.empty:
        raise ValueError(f"No labeled rows in partition '{partition}'")
    scorer = Scorer(name, params, seed)
    scorer.fit(design_matrix(part, features), part[LABEL_COLUMN].to_numpy(), group_sizes(part))
    return scorer


def _native_importances(scorer: Scorer, n_features: int) -> list[float | None]:
    est = scorer.model
    if hasattr(est, "steps"):
        est = est.steps[-1][1]
    raw = getattr(est, "feature_importances_", None)
    if raw is None and hasattr(est, "coef_"):
        raw = np.abs(np.asarray(est.coef_)).ravel()
    if raw is None or len(raw) != n_features:
        return [None] * n_features
    return [float(v) for v in raw]


def feature_importance_mrr(part: pd.DataFrame, scorer: Scorer, features: list[str], k: int = TOP_K,
                           expected_entries: pd.DataFrame | None = None, repeats: int = 3,
                           seed: int = 42) -> pd.DataFrame:
    """Permutation importance measured directly in MRR@k drop on `part` (works for every model, including HGB)."""
    X = design_matrix(part, features)
    base = mrr_report(part, scorer.score(X), k, expected_entries)
    base_mrr = base.get(f"MRR@{k}") or 0.0
    base_manual = base.get(f"MRR@{k}_manual")
    native = _native_importances(scorer, len(features))
    rng = np.random.default_rng(seed)

    rows = []
    for col_idx, name in enumerate(features):
        drops, manual_drops = [], []
        X_perm = X.copy()
        for _ in range(repeats):
            X_perm[:, col_idx] = rng.permutation(X[:, col_idx])
            rep = mrr_report(part, scorer.score(X_perm), k, expected_entries)
            drops.append(base_mrr - (rep.get(f"MRR@{k}") or 0.0))
            if base_manual is not None and rep.get(f"MRR@{k}_manual") is not None:
                manual_drops.append(base_manual - rep[f"MRR@{k}_manual"])
        rows.append({
            "feature": name,
            f"mrr@{k}_drop": float(np.mean(drops)),
            f"mrr@{k}_drop_std": float(np.std(drops)),
            f"mrr@{k}_manual_drop": float(np.mean(manual_drops)) if manual_drops else None,
            "native_importance": native[col_idx],
        })
    return pd.DataFrame(rows).sort_values(
        [f"mrr@{k}_drop", "native_importance"], ascending=[False, False], na_position="last",
    ).reset_index(drop=True)


def append_experiment_log(out_dir: str | Path, record: dict[str, Any]) -> Path:
    """Append one experiment record to `experiment_log.jsonl` and refresh `experiment_log.csv` (never overwrites)."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    entry = {"timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), **record}
    jsonl_path = out / "experiment_log.jsonl"
    with jsonl_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    flat_rows = []
    with jsonl_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            item = json.loads(line)
            flat_rows.append({
                k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v)
                for k, v in item.items()
            })
    pd.DataFrame(flat_rows).to_csv(out / "experiment_log.csv", index=False)
    return jsonl_path
