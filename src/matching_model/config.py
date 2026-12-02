"""Column names and constants of the matching model. Change them here if members 2/3 use other names."""

ENTRY_KEYS = ["arxiv_id", "citation_key"]  # one BibTeX entry = one ranking group
GROUP_COLUMNS = ENTRY_KEYS
CAND_COLUMN = "ref_arxiv_id"  # candidate reference of a row (member 3's features.parquet)
LABEL_COLUMN = "label"  # 1 true reference, 0 not, NaN = entry not labeled
SOURCE_COLUMN = "source"  # manual / auto
TOP_K = 5

# The train partition of the real corpus is ~99.9% automatically labeled publications (~18.8M candidate rows).
# By default every manual publication is kept and at most this many auto publications are drawn (seeded).
# Use `--max-auto-pubs 0` to train on all of them.
MAX_AUTO_TRAIN_PUBS = 3000

# Member 2's label tables (labeled_entries / manual_labels / auto_labels) use these columns.
LABEL_STATUS_COLUMN = "label_status"  # matched | no_match
GROUNDTRUTH_COLUMN = "groundtruth_arxiv_id"
LABEL_SOURCE_COLUMN = "label_source"  # manual | auto

# Never used as model features (includes member 2/3 bookkeeping columns to guard against leakage).
META_COLUMNS = {
    *ENTRY_KEYS, CAND_COLUMN, LABEL_COLUMN, SOURCE_COLUMN, LABEL_SOURCE_COLUMN, LABEL_STATUS_COLUMN,
    "match_rule", "match_score", "partition", GROUNDTRUTH_COLUMN, "_pub",
    "bib_cited_arxiv_id", "bib_doi_arxiv_year",
}
