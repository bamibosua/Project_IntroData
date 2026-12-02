"""Shared helpers of the matching model (Milestone 3, member 4): data loading, models, MRR@5.

Input contract (what members 2 and 3 hand over; column names are configurable in `config.py`):

* features table (member 3, `features.parquet`; csv / jsonl also work): ONE ROW PER (BibTeX entry, candidate reference)
    arxiv_id        publication the entry belongs to
    citation_key    BibTeX entry name
    ref_arxiv_id    arXiv ID of the candidate reference (the crawled reference of the same publication)
    <anything else numeric>  -> model features. `null` means "no evidence" (e.g. no year to compare) and is kept as
                                missing: tree models read it natively, linear / forest models median-impute it.
  Optionally a `label` column (1 = true reference, 0 = not, empty = entry not labeled).
* labels (member 2): `--labels labeled_entries.parquet` or `--labels manual_labels.parquet,auto_labels.parquet`
    (manual first so that it wins). Columns: arxiv_id, citation_key, label_status (matched | no_match),
    groundtruth_arxiv_id [, label_source]. Every candidate row of a labeled entry gets label 1 when
    label_status == matched and ref_arxiv_id == groundtruth_arxiv_id, else 0; unlabeled entries get no label.
* splits (member 2): `publication_splits.parquet` / `.csv` (arxiv_id, partition [, label_source]) or a JSON
  {"train": [...], "valid": [...], "test": [...]} (optional "manual": [...], "auto": [...]).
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

PARTITIONS = ("train", "valid", "test")

# --------------------------------------------------------------------------------------------- data


def pub_variants(pubs) -> list[str]:
    """Each publication in both spellings (`2511.11709` and the M2 folder form `2511-11709`) for parquet filters."""
    out = set()
    for pub in pubs:
        pub = str(pub)
        out.add(pub)
        out.add(re.sub(r"^(\d{4})[.-](\d{4,5})", r"\1.\2", pub))
        out.add(re.sub(r"^(\d{4})[.-](\d{4,5})", r"\1-\2", pub))
    return sorted(out)


def load_table(path: str | Path, pubs=None, columns: list[str] | None = None) -> pd.DataFrame:
    """Read a table. For parquet, `pubs` pushes an arxiv_id filter down so that only those publications are read."""
    path = Path(path)
    suffix = path.suffix.lower()
    # IDs must stay text: read as numbers, arXiv IDs such as 2511.10 would silently become 2511.1.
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
            for src_name in ("manual", "auto"):
                splits[src_name] = table.loc[table[LABEL_SOURCE_COLUMN] == src_name, ENTRY_KEYS[0]].dropna().astype(str).tolist()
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


def _pub_key(series: pd.Series) -> pd.Series:
    """`2511-11709` (M2 folder name) and `2511.11709` (arXiv ID) are the same publication: compare them alike."""
    return series.astype(str).str.replace(r"^(\d{4})-(\d{4,5})", r"\1.\2", regex=True)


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
    """Add `label` to every candidate row: 1 = the entry's labeled true reference, 0 = any other candidate of a
    labeled entry (all rows of a `no_match` entry are 0), NaN = the entry is not labeled (no row is invented)."""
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


def expected_labeled_entries(splits: dict[str, list[str]], labels: pd.DataFrame | None,
                             partition: str) -> pd.DataFrame | None:
    """All labeled entries that belong to `partition` according to member 2's splits + labels (exact |Q|)."""
    if labels is None:
        return None
    pubs = set(_pub_key(pd.Series(splits.get(partition, []), dtype=str)))
    sub = labels[labels["_pub"].isin(pubs)].copy()
    if sub.empty:
        return pd.DataFrame(columns=[*ENTRY_KEYS, "_pub", SOURCE_COLUMN, "has_truth", GROUNDTRUTH_COLUMN])
    src_map = {_pub: name for name in ("manual", "auto")
               for _pub in _pub_key(pd.Series(splits.get(name, []), dtype=str))}
    sub[SOURCE_COLUMN] = sub[LABEL_SOURCE_COLUMN].fillna(sub["_pub"].map(src_map)).fillna("unknown")
    sub["has_truth"] = sub[LABEL_STATUS_COLUMN] == "matched"
    return sub[[*ENTRY_KEYS, "_pub", SOURCE_COLUMN, "has_truth", GROUNDTRUTH_COLUMN]].reset_index(drop=True)


def check_coverage(df: pd.DataFrame, splits: dict[str, list[str]], labels: pd.DataFrame | None,
                   partition: str, strict: bool = False) -> pd.DataFrame | None:
    """Verify that `features.parquet` covers every split publication and labeled entry of `partition`.

    Returns the expected labeled entries table (so MRR@5 always uses the exact |Q| denominator per matching.md).
    """
    expected_pubs = set(_pub_key(pd.Series(splits.get(partition, []), dtype=str)))
    part_df = df[df["partition"] == partition]
    actual_pubs = set(_pub_key(part_df[ENTRY_KEYS[0]])) if not part_df.empty else set()
    missing_pubs = sorted(expected_pubs - actual_pubs)

    expected = expected_labeled_entries(splits, labels, partition)
    missing_entries = 0
    if expected is not None and not expected.empty:
        present_keys = set(zip(_pub_key(part_df[ENTRY_KEYS[0]]), part_df[ENTRY_KEYS[1]])) if not part_df.empty else set()
        present_mask = [k in present_keys for k in zip(expected["_pub"], expected[ENTRY_KEYS[1]])]
        missing_entries = int(len(expected) - sum(present_mask))

    if missing_pubs or missing_entries:
        msg = (f"[WARN] Partition '{partition}' is incomplete in features: "
               f"{len(actual_pubs)}/{len(expected_pubs)} publications present"
               + (f", {missing_entries}/{len(expected)} labeled entries missing (scored 0 in |Q|)"
                  if expected is not None else "")
               + (f"; sample missing pubs={missing_pubs[:5]}" if missing_pubs else ""))
        if strict:
            raise ValueError(msg.replace("[WARN] ", ""))
        print(msg)
    return expected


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
        if LABEL_SOURCE_COLUMN in df.columns:  # entry-level source from the label table, split-level otherwise
            df[SOURCE_COLUMN] = df[LABEL_SOURCE_COLUMN].fillna(from_split).fillna("unknown")
        else:
            df[SOURCE_COLUMN] = from_split.fillna("unknown")
    return df.drop(columns=[LABEL_SOURCE_COLUMN], errors="ignore")


def load_dataset(features_path, splits_path, labels_path=None, partitions=PARTITIONS,
                 max_auto_train: int | None = MAX_AUTO_TRAIN_PUBS, seed: int = 42) -> pd.DataFrame:
    """Features of the requested partitions with `label`, `partition`, `source` attached (nothing else is read)."""
    splits = load_splits(splits_path)
    chosen = select_publications(splits, partitions, max_auto_train, seed)
    sub = {**{k: v for k, v in splits.items() if k in ("manual", "auto")}, **chosen}
    df = load_table(features_path, pubs=[p for pubs in chosen.values() for p in pubs])
    df = _slim(df)
    if labels_path:
        df = attach_labels(df, load_labels(labels_path))
    elif LABEL_COLUMN not in df.columns:
        raise ValueError("The features table has no `label` column: pass --labels (member 2's labeled_entries.parquet "
                         "or manual_labels.parquet,auto_labels.parquet)")
    df = attach_partition(df, sub)
    print(f"[DATA] {len(df):,} candidate rows, {df[ENTRY_KEYS[0]].nunique():,} publications "
          f"{df['partition'].value_counts().to_dict()}")
    return df


def iter_feature_chunks(features_path, pubs: list[str], chunk: int = 500) -> Iterator[pd.DataFrame]:
    """Features of `pubs`, a few hundred publications at a time (the full corpus has ~19M candidate rows)."""
    path = Path(features_path)
    if path.suffix.lower() == ".parquet":
        for start in range(0, len(pubs), chunk):
            yield _slim(load_table(path, pubs=pubs[start:start + chunk]))
        return
    whole = load_table(path)
    key = _pub_key(whole[ENTRY_KEYS[0]])
    wanted = list(_pub_key(pd.Series(pubs, dtype=str)))
    for start in range(0, len(wanted), chunk):
        yield _slim(whole[key.isin(set(wanted[start:start + chunk]))].reset_index(drop=True))


def _slim(df: pd.DataFrame) -> pd.DataFrame:
    """float64 -> float32 (half the memory; feature columns that contain nulls come back from parquet as float64)."""
    wide = [c for c in df.columns if df[c].dtype == np.float64 and c not in META_COLUMNS]
    return df.astype({c: np.float32 for c in wide}) if wide else df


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
    """Feature matrix with NaN kept: member 3 writes null for "no evidence", which is not the same as 0
    (`year_abs_diff == 0` means the same year, null means a year is missing)."""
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

    # -- construction -------------------------------------------------------------------------
    def _build(self):
        name, p, seed = self.name, self.params, self.seed
        if name == "logreg":  # no native NaN support: median-impute (fitted on train, inside the pipeline)
            from sklearn.impute import SimpleImputer
            from sklearn.linear_model import LogisticRegression
            from sklearn.pipeline import make_pipeline
            from sklearn.preprocessing import StandardScaler
            return make_pipeline(SimpleImputer(strategy="median", keep_empty_features=True), StandardScaler(),
                                 LogisticRegression(max_iter=1000, class_weight="balanced", random_state=seed, **p))
        if name == "rf":
            from sklearn.ensemble import RandomForestClassifier
            from sklearn.impute import SimpleImputer
            from sklearn.pipeline import make_pipeline
            return make_pipeline(SimpleImputer(strategy="median", keep_empty_features=True),
                                 RandomForestClassifier(n_estimators=300, n_jobs=-1, class_weight="balanced_subsample",
                                                        random_state=seed, **p))
        if name == "hgb":  # sklearn gradient boosting: reads NaN natively, no extra dependency, strong default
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
                     expected_entries: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per labeled entry: 1/rank of the true reference inside top k (0 when absent, no truth, or 0 candidates)."""
    work = df[ENTRY_KEYS + [CAND_COLUMN, LABEL_COLUMN, SOURCE_COLUMN]].copy()
    work["_score"] = scores
    work = work.sort_values(ENTRY_KEYS + ["_score"], ascending=[True, True, False], kind="stable")
    work["_rank"] = work.groupby(ENTRY_KEYS).cumcount() + 1
    rows = []
    seen = set()
    for key, group in work.groupby(ENTRY_KEYS, sort=False):
        truth = group[group[LABEL_COLUMN] == 1]
        rank = None if truth.empty else int(truth["_rank"].min())
        rows.append({ENTRY_KEYS[0]: key[0], ENTRY_KEYS[1]: key[1], SOURCE_COLUMN: group[SOURCE_COLUMN].iloc[0],
                     "has_truth": rank is not None, "rank": rank,
                     "rr": (1.0 / rank) if rank is not None and rank <= k else 0.0,
                     "missing_candidates": False})
        seen.add((re.sub(r"^(\d{4})-(\d{4,5})", r"\1.\2", str(key[0])), key[1]))
    if expected_entries is not None and not expected_entries.empty:
        # Never shrink |Q| silently: expected labeled entries with 0 feature rows score 0.0.
        cols = zip(
            expected_entries[ENTRY_KEYS[0]], expected_entries[ENTRY_KEYS[1]],
            expected_entries["_pub"], expected_entries[SOURCE_COLUMN], expected_entries["has_truth"],
        )
        for aid, ckey, pub, src, has_truth in cols:
            if (pub, ckey) not in seen:
                rows.append({ENTRY_KEYS[0]: aid, ENTRY_KEYS[1]: ckey, SOURCE_COLUMN: src,
                             "has_truth": bool(has_truth), "rank": None, "rr": 0.0, "missing_candidates": True})
    return pd.DataFrame(rows)


def mrr_report(df: pd.DataFrame, scores: np.ndarray, k: int = TOP_K,
               expected_entries: pd.DataFrame | None = None) -> dict[str, Any]:
    """MRR@k as matching.md defines it (every labeled entry counts, no-truth/missing entries score 0) + Oracle ceiling."""
    rr = reciprocal_ranks(df, scores, k, expected_entries)
    if rr.empty:
        return {"entries": 0, f"MRR@{k}": None}
    with_truth = rr[rr["has_truth"]]
    oracle = float(len(with_truth) / len(rr))
    report: dict[str, Any] = {
        "entries": int(len(rr)),
        "entries_with_true_reference": int(len(with_truth)),
        "entries_missing_from_features": int(rr["missing_candidates"].sum()),
        f"MRR@{k}": float(rr["rr"].mean()),
        f"MRR@{k}_oracle_ceiling": oracle,
        f"MRR@{k}_only_entries_with_true_reference": float(with_truth["rr"].mean()) if len(with_truth) else None,
        "hit@1": float((with_truth["rank"] == 1).mean()) if len(with_truth) else None,
        f"hit@{k}": float((with_truth["rank"] <= k).mean()) if len(with_truth) else None,
    }
    for name, part in rr.groupby(SOURCE_COLUMN):
        p_truth = part[part["has_truth"]]
        report[f"MRR@{k}_{name}"] = float(part["rr"].mean())
        report[f"MRR@{k}_oracle_{name}"] = float(len(p_truth) / len(part))
        report[f"MRR@{k}_with_truth_{name}"] = float(p_truth["rr"].mean()) if len(p_truth) else None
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


def _native_importances(scorer: Scorer, n_features: int) -> list[float | None]:
    """Read built-in feature importances / |coef_| when the estimator exposes them (None for HGB)."""
    est = scorer.model
    if hasattr(est, "steps"):  # sklearn Pipeline -> final estimator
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
    base_truth = base.get(f"MRR@{k}_only_entries_with_true_reference") or 0.0
    base_manual = base.get(f"MRR@{k}_manual")
    native = _native_importances(scorer, len(features))
    rng = np.random.default_rng(seed)

    rows = []
    for col_idx, name in enumerate(features):
        drops, truth_drops, manual_drops = [], [], []
        X_perm = X.copy()
        for _ in range(repeats):
            X_perm[:, col_idx] = rng.permutation(X[:, col_idx])
            rep = mrr_report(part, scorer.score(X_perm), k, expected_entries)
            drops.append(base_mrr - (rep.get(f"MRR@{k}") or 0.0))
            truth_drops.append(base_truth - (rep.get(f"MRR@{k}_only_entries_with_true_reference") or 0.0))
            if base_manual is not None and rep.get(f"MRR@{k}_manual") is not None:
                manual_drops.append(base_manual - rep[f"MRR@{k}_manual"])
        rows.append({
            "feature": name,
            f"mrr@{k}_drop": float(np.mean(drops)),
            f"mrr@{k}_drop_std": float(np.std(drops)),
            f"mrr@{k}_with_truth_drop": float(np.mean(truth_drops)),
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

    # Keep a flat CSV summary beside the JSONL so experiments can be opened directly in Excel / poster charts.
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
