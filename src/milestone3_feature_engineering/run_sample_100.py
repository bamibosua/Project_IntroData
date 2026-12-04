"""Run the existing Milestone 3 feature pipeline on 100 real publications."""

from __future__ import annotations

import argparse
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd
import pyarrow.parquet as pq
from threadpoolctl import threadpool_limits

from src.m3_cleaning.cleaning import parse_bib, text
from src.m3_paths import CLEANED_DIR, LABEL_FILES, LABELS_DIR, M3_DATA, PROJECT_ROOT, feature_inputs
from src.matching_model.tuning import identifier_ablation
from src.milestone3_feature_engineering.feature_engineering.feature_selection import (
    EPRINT_ARXIV_ID_MATCH, IDENTIFIER_FEATURES,
)
from src.milestone3_feature_engineering.feature_engineering.run_feature_pipeline import pipeline

PAPER_COUNT = 100
EPRINT_FIELDS = ("eprint", "archiveprefix")
PAIR_KEYS = ["arxiv_id", "citation_key", "ref_arxiv_id"]


def select_publications(splits: pd.DataFrame, seed: int) -> pd.DataFrame:
    """Keep all manual and held-out publications, then sample automatic train publications."""
    auto_train = splits["partition"].eq("train") & splits["label_source"].isin(["auto", "automatic"])
    fixed = splits.loc[~auto_train]
    remaining = PAPER_COUNT - len(fixed)
    if not 0 <= remaining <= int(auto_train.sum()):
        raise ValueError("Cannot keep all manual and held-out publications in a 100-paper sample")
    sampled = splits.loc[auto_train].sort_values("arxiv_id").sample(n=remaining, random_state=seed)
    return pd.concat([fixed, sampled], ignore_index=True).sort_values(["partition", "arxiv_id"])


def add_missing_eprint_columns(bib: pd.DataFrame, reference_output: Path) -> pd.DataFrame:
    missing = [name for name in EPRINT_FIELDS if name not in bib]
    if not missing:
        return bib

    # [THÊM] Chỉ bổ sung cột thiếu vào bản sao dùng thử từ BibTeX M2, ghép đúng ID và citation key.
    source = reference_output / "papers_with_ref"
    if not source.is_dir():
        raise FileNotFoundError(f"Missing {source}. Set --reference-output to the M2 output directory.")
    values = {}
    missing_files = []
    parse_errors = 0
    for paper in bib["arxiv_id"].unique():
        folder = paper.replace(".", "-", 1).replace("/", "-")
        path = source / folder / "references.bib"
        if not path.is_file():
            missing_files.append(paper)
            continue
        entries = defaultdict(set)
        for entry, error in parse_bib(path.read_text(encoding="utf-8-sig")):
            if error:
                parse_errors += 1
                continue
            entries[entry["ID"]].add(tuple(text(entry.get(name)) for name in missing))
        values.update({(paper, key): next(iter(fields)) for key, fields in entries.items() if len(fields) == 1})

    if not values:
        raise ValueError("No M2 BibTeX keys found for the sample. Check --reference-output.")
    keys = list(bib[["arxiv_id", "citation_key"]].itertuples(index=False, name=None))
    for index, name in enumerate(missing):
        bib[name] = pd.Series(
            [values[key][index] if key in values else None for key in keys], index=bib.index, dtype="string",
        )
    counts = bib[missing].notna().sum().to_dict()
    print(f"[M2] Backfilled {counts}; parse errors={parse_errors}; missing files={missing_files}", flush=True)
    return bib


def export_review(run: Path, sample: pd.DataFrame, bib: pd.DataFrame) -> None:
    """Export the paper list and a CSV of all pairs with a comparable eprint."""
    columns = [*PAIR_KEYS, "partition", "label_source", "label_status", "groundtruth_arxiv_id", "label",
               *IDENTIFIER_FEATURES, "bib_arxiv_id_ambiguous", "title_exact"]
    features = pd.read_parquet(run / "feature.parquet", columns=columns)
    scored = features.loc[features[EPRINT_ARXIV_ID_MATCH].notna()]
    metadata = [*PAIR_KEYS, "bib_eprint", "bib_archiveprefix", "bib_doi", "bib_title", "ref_title"]
    pairs = pd.read_parquet(run / "candidate_pairs_clean.parquet", columns=metadata)
    review = scored.merge(pairs, on=PAIR_KEYS, validate="one_to_one")
    review.sort_values(PAIR_KEYS).to_csv(run / "identifier_review.csv", index=False, encoding="utf-8-sig")

    summary = sample.set_index("arxiv_id")
    summary["bibtex_entries_with_eprint"] = bib["eprint"].notna().groupby(bib["arxiv_id"]).sum()
    summary["candidate_pairs"] = features.groupby("arxiv_id").size()
    summary["candidate_pairs_with_eprint_score"] = scored.groupby("arxiv_id").size()
    summary["candidate_pairs_with_eprint_match"] = scored[EPRINT_ARXIV_ID_MATCH].groupby(scored["arxiv_id"]).sum()
    for column in ("bibtex_entries_with_eprint", "candidate_pairs", "candidate_pairs_with_eprint_score",
                   "candidate_pairs_with_eprint_match"):
        summary[column] = summary[column].fillna(0).astype("int64")
    summary.to_csv(run / "sample_papers.csv", encoding="utf-8-sig")
    print(f"[SAMPLE] {len(summary)} papers; {len(features):,} candidate pairs; "
          f"{len(review):,} pairs with eprint scores", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cleaned-dir", type=Path, default=CLEANED_DIR)
    parser.add_argument("--labels-dir", type=Path, default=LABELS_DIR)
    parser.add_argument("--reference-output", type=Path, default=PROJECT_ROOT.parent / "reference_output",
                        help="M2 output directory used only if the cleaned eprint columns are missing")
    parser.add_argument("--output", type=Path, default=M3_DATA / "samples" / "identifier_100")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    paths = feature_inputs(args.cleaned_dir, args.labels_dir)
    sample = select_publications(pd.read_parquet(paths[-1]), args.seed)
    paper_filter = [("arxiv_id", "in", sample["arxiv_id"].tolist())]
    bib = add_missing_eprint_columns(pd.read_parquet(paths[0], filters=paper_filter), args.reference_output)
    print("[SAMPLE] Papers per split: " + str(sample.groupby("partition").size().to_dict()), flush=True)

    # [THÊM] Chạy lại các hàm hiện có với bản sao 100 paper và ghi vào một lượt riêng.
    with TemporaryDirectory(prefix="m3-sample-100-") as directory:
        temp = Path(directory)
        cleaned, labels = temp / "cleaned", temp / "labels"
        cleaned.mkdir()
        labels.mkdir()
        bib.to_parquet(cleaned / paths[0].name, index=False)
        pq.write_table(pq.read_table(paths[1], filters=paper_filter), cleaned / paths[1].name)
        for path in paths[2:-1]:
            pq.write_table(pq.read_table(path, filters=paper_filter), labels / path.name)
        split_path = labels / LABEL_FILES[-1]
        sample.to_parquet(split_path, index=False)
        run = pipeline(cleaned, args.output.resolve(), labels_dir=labels)
        export_review(run, sample, bib)
        with threadpool_limits(limits=4):
            identifier_ablation(run, split_path, out_dir=run / "ablation", seed=args.seed,
                                max_auto_train=0, strict=True)
    print(f"[SAMPLE OUTPUT] {run}", flush=True)


if __name__ == "__main__":
    main()
