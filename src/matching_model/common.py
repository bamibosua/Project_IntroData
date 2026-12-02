"""Shared helpers of the matching model (Milestone 3, member 4): data loading, models, MRR@5.

Input contract (what members 2 and 3 hand over; column names are configurable in `config.py`):

* features table (csv / jsonl / parquet): ONE ROW PER (BibTeX entry, candidate reference) pair
    arxiv_id        publication the entry belongs to
    citation_key    BibTeX entry name
    ref_arxiv_id    arXiv ID of the candidate reference (the crawled reference of the same publication)
    label           1 = true reference, 0 = not; EMPTY for entries that are not labeled.
                    A labeled entry without a true reference has label 0 on every one of its rows.
    <anything else numeric>  -> model features (similarities, year difference, ...)
  optional column `source` = "manual" | "auto" (only used for a per-source MRR report).
* splits json (member 2): {"train": [arxiv_id, ...], "valid": [...], "test": [...]}
  optional "manual": [...], "auto": [...] lists, used when the features table has no `source` column.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .config import (CAND_COLUMN, ENTRY_KEYS, GROUP_COLUMNS, LABEL_COLUMN, META_COLUMNS, SOURCE_COLUMN, TOP_K)
from src.milestone3_feature_engineering.feature_engineering.feature_selection import (
    DEFAULT_FEATURE_SET, FEATURE_SET_METADATA, TFIDF_COLUMN,
)

# --------------------------------------------------------------------------------------------- data


def load_table(path: str | Path) -> pd.DataFrame:
    path = Path(path)
    suffix = path.suffix.lower()
    # IDs must stay text: read as numbers, arXiv IDs such as 2511.10 would silently become 2511.1.
    ids = {c: str for c in (*ENTRY_KEYS, CAND_COLUMN)}
    if suffix == ".parquet":
        return pd.read_parquet(path)
    if suffix in (".jsonl", ".ndjson"):
        return pd.read_json(path, lines=True, dtype=ids)
    if suffix == ".csv":
        return pd.read_csv(path, dtype={c: str for c in ids if c in pd.read_csv(path, nrows=0).columns})
    raise ValueError(f"Unsupported table format: {path} (use .parquet, .jsonl or .csv)")


def _parquet_feature_columns(path, feature_set, required_features, legacy_names=None):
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
            raise ValueError(f"Unknown feature set {selected} in {path}")
        names = sets[selected]
    else:
        if feature_set not in (None, "E1"):
            raise ValueError(f"Feature set {feature_set} requires a V2 feature export: {path}")
        # Older standalone outputs can contain a retired, all-null TF-IDF column.
        names = legacy_names if legacy_names is not None else [name for name in numeric if name != TFIDF_COLUMN]

    if (not isinstance(names, list) or not names
            or any(not isinstance(name, str) or name not in numeric for name in names)
            or len(set(names)) != len(names)):
        raise ValueError(f"Invalid or missing model feature columns in {path}: {names}")
    return names, schema.names


def load_feature_data(path: str | Path, partitions=("train", "valid", "test"),
                      *, feature_set=None, required_features=None) -> pd.DataFrame:
    """Load one experiment or the exact columns of a previously fitted model."""
    path = Path(path)
    shared = [*ENTRY_KEYS, CAND_COLUMN, LABEL_COLUMN, "partition", "label_source"]
    if not path.is_dir():
        if path.suffix.lower() != ".parquet":
            if feature_set is not None:
                raise ValueError("Named feature sets require a Parquet export")
            return load_table(path)
        names, available = _parquet_feature_columns(path, feature_set, required_features)
        columns = [name for name in shared if name in available] + names
        if "source" in available:
            columns.append("source")
        return pd.read_parquet(path, columns=columns)

    if not (path / "COMPLETE").is_file():
        raise ValueError(f"Feature run is incomplete: {path}")
    features_dir = path / "features"
    legacy_names = None
    if not features_dir.is_dir():
        features_dir = path
        legacy_names = json.loads((path / "feature_columns.json").read_text(encoding="utf-8"))

    frames = []
    expected = None
    for partition in partitions:
        table_path = features_dir / f"{partition}_features.parquet"
        names, _ = _parquet_feature_columns(table_path, feature_set, required_features, legacy_names)
        if expected is not None and names != expected:
            raise ValueError(f"Inconsistent model feature columns in {table_path}")
        expected = names
        frame = pd.read_parquet(table_path, columns=[*shared, *names])
        if not frame["partition"].eq(partition).fillna(False).all():
            raise ValueError(f"Unexpected split in {table_path}")
        frames.append(frame)
    return frames[0] if len(frames) == 1 else pd.concat(frames, ignore_index=True)


def no_candidate_labels(path: str | Path, partition: str, splits) -> pd.DataFrame | None:
    path = Path(path)
    if not path.is_dir():
        return None
    entries = pd.read_parquet(path / "entry_index.parquet",
                              columns=[*ENTRY_KEYS, "partition", "label_source", "label_status", "candidate_count"],
                              filters=[("partition", "=", partition), ("candidate_count", "=", 0)])
    entries = attach_partition(entries, splits)
    labeled_empty = entries["label_status"].isin(["matched", "no_match"])
    return entries.loc[labeled_empty, [*ENTRY_KEYS, SOURCE_COLUMN]]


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


def load_splits(path: str | Path) -> dict[str, list[str]]:
    """Load splits from member 2's `publication_splits.parquet`/`.csv` OR a `{train, valid, test}` JSON."""
    path = Path(path)
    if path.suffix.lower() in (".parquet", ".csv", ".jsonl", ".ndjson"):
        table = load_table(path)
        for col in (ENTRY_KEYS[0], "partition"):
            if col not in table.columns:
                raise ValueError(f"Split table {path} must have column '{col}'")
        splits: dict[str, list[str]] = {}
        for name in ("train", "valid", "test"):
            pubs = table.loc[table["partition"] == name, ENTRY_KEYS[0]].dropna().astype(str).tolist()
            if not pubs:
                raise ValueError(f"Split table {path} has no publications for '{name}'")
            splits[name] = pubs
        if "label_source" in table.columns:
            for src_name in ("manual", "auto"):
                splits[src_name] = table.loc[table["label_source"] == src_name, ENTRY_KEYS[0]].dropna().astype(str).tolist()
        return splits

    splits = json.loads(path.read_text(encoding="utf-8"))
    for name in ("train", "valid", "test"):
        if name not in splits or not splits[name]:
            raise ValueError(f"Split file must list publications for '{name}'")
    overlap = (set(splits["train"]) & set(splits["valid"])) | (set(splits["train"]) & set(splits["test"])) \
        | (set(splits["valid"]) & set(splits["test"]))
    if overlap:
        raise ValueError(f"Publications appear in more than one split: {sorted(overlap)[:5]}")
    return splits


def _pub_key(series: pd.Series) -> pd.Series:
    """`2511-11709` (M2 folder name) and `2511.11709` (arXiv ID) are the same publication: compare them alike."""
    return series.astype(str).str.replace(r"^(\d{4})-(\d{4,5})", r"\1.\2", regex=True)


def attach_partition(df: pd.DataFrame, splits: dict[str, list[str]]) -> pd.DataFrame:
    """Add `partition` (train/valid/test) and normalize `source` (manual/auto); drop unsplit publications."""
    key = _pub_key(df[ENTRY_KEYS[0]])
    part = {}
    for name in ("train", "valid", "test"):
        for publication in _pub_key(pd.Series(splits[name], dtype="string")):
            if publication in part and part[publication] != name:
                raise ValueError(f"Publication appears in multiple splits: {publication}")
            part[publication] = name
    assigned = key.map(part)
    if "partition" in df:
        conflicting = df["partition"].notna() & df["partition"].ne(assigned).fillna(True)
        if conflicting.any():
            raise ValueError("Feature partitions disagree with the supplied publication splits")
    df = df.copy()
    df["partition"] = assigned
    keep = df["partition"].notna()
    df, key = df[keep].reset_index(drop=True), key[keep].reset_index(drop=True)
    if SOURCE_COLUMN not in df.columns:
        if "label_source" in df.columns:
            df[SOURCE_COLUMN] = df["label_source"].fillna("unknown")
        else:
            src = {_pub: name for name in ("manual", "auto") for _pub in _pub_key(pd.Series(splits.get(name, [])))}
            df[SOURCE_COLUMN] = key.map(src).fillna("unknown")
    return df


def feature_columns(df: pd.DataFrame, exclude: tuple[str, ...] | list[str] = ()) -> list[str]:
    """Every numeric column that is not an identifier / label / bookkeeping column (minus `exclude`).

    Exclude any column derived from the labels or from the automatic labeler's own score: a model that sees
    the rule that created the auto labels only learns that rule and inflates the MRR of the auto publications.
    """
    cols = [c for c in df.columns
            if c not in META_COLUMNS and c not in set(exclude) and pd.api.types.is_numeric_dtype(df[c])]
    if not cols:
        raise ValueError("No numeric feature columns found in the features table")
    return cols


def design_matrix(df: pd.DataFrame, features: list[str]) -> np.ndarray:
    missing = set(features) - set(df.columns)
    if missing:
        raise ValueError(f"The model expects missing features: {sorted(missing)}. Train with the current feature set.")
    return df[features].to_numpy(dtype=np.float32, na_value=0.0)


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

    # -- construction -------------------------------------------------------------------------
    def _build(self):
        name, p, seed = self.name, self.params, self.seed
        if name == "logreg":
            from sklearn.linear_model import LogisticRegression
            from sklearn.pipeline import make_pipeline
            from sklearn.preprocessing import StandardScaler
            return make_pipeline(StandardScaler(), LogisticRegression(
                max_iter=1000, class_weight="balanced", random_state=seed, **p))
        if name == "rf":
            from sklearn.ensemble import RandomForestClassifier
            return RandomForestClassifier(n_estimators=300, n_jobs=-1, class_weight="balanced_subsample",
                                          random_state=seed, **p)
        if name == "hgb":  # sklearn gradient boosting: no extra dependency, strong default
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

    # -- training / scoring ---------------------------------------------------------------------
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


MODEL_NAMES = ("logreg", "rf", "hgb", "lgbm", "lgbm_ranker", "xgb", "xgb_ranker")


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
                     *, empty_entries: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per labeled entry: its 1/rank of the true reference inside the top k (0 when absent / no truth)."""
    work = df[ENTRY_KEYS + [CAND_COLUMN, LABEL_COLUMN, SOURCE_COLUMN]].copy()
    work["_score"] = scores
    work = work.sort_values(ENTRY_KEYS + ["_score"], ascending=[True, True, False], kind="stable")
    work["_rank"] = work.groupby(ENTRY_KEYS).cumcount() + 1
    rows = []
    for key, group in work.groupby(ENTRY_KEYS, sort=False):
        truth = group[group[LABEL_COLUMN] == 1]
        if truth.empty:
            rank = None
        else:
            rank = int(truth["_rank"].min())
        rows.append({ENTRY_KEYS[0]: key[0], ENTRY_KEYS[1]: key[1], SOURCE_COLUMN: group[SOURCE_COLUMN].iloc[0],
                     "has_truth": rank is not None, "rank": rank,
                     "rr": (1.0 / rank) if rank is not None and rank <= k else 0.0})
    if empty_entries is not None:
        # A labeled entry with no candidates contributes zero to the MRR denominator.
        rows.extend({**entry, "has_truth": False, "rank": None, "rr": 0.0}
                    for entry in empty_entries.to_dict("records"))
    return pd.DataFrame(rows, columns=[*ENTRY_KEYS, SOURCE_COLUMN, "has_truth", "rank", "rr"])


def mrr_report(df: pd.DataFrame, scores: np.ndarray, k: int = TOP_K,
               *, empty_entries: pd.DataFrame | None = None) -> dict[str, Any]:
    """MRR@k as the statement defines it (every labeled entry counts, no-truth entries score 0) plus extras."""
    rr = reciprocal_ranks(df, scores, k, empty_entries=empty_entries)
    if rr.empty:
        return {"entries": 0, f"MRR@{k}": None}
    with_truth = rr[rr["has_truth"]]
    report: dict[str, Any] = {
        "entries": int(len(rr)),
        "entries_with_true_reference": int(len(with_truth)),
        f"MRR@{k}": float(rr["rr"].mean()),
        f"MRR@{k}_only_entries_with_true_reference": float(with_truth["rr"].mean()) if len(with_truth) else None,
        "hit@1": float((with_truth["rank"] == 1).mean()) if len(with_truth) else None,
        f"hit@{k}": float((with_truth["rank"] <= k).mean()) if len(with_truth) else None,
    }
    for name, part in rr.groupby(SOURCE_COLUMN):
        report[f"MRR@{k}_{name}"] = float(part["rr"].mean())
        report[f"entries_{name}"] = int(len(part))
    return report


def fit_on_partition(df: pd.DataFrame, name: str, params: dict[str, Any] | None, features: list[str],
                     partition: str = "train", seed: int = 42) -> Scorer:
    part = sorted_for_groups(labeled(df[df["partition"] == partition]))
    if part.empty:
        raise ValueError(f"No labeled rows in partition '{partition}'")
    scorer = Scorer(name, params, seed)
    scorer.fit(design_matrix(part, features), part[LABEL_COLUMN].to_numpy(), group_sizes(part))
    return scorer
