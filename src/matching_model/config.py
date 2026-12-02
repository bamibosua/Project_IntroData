"""Column names and constants of the matching model. Change them here if members 2/3 use other names."""

ENTRY_KEYS = ["arxiv_id", "citation_key"]  # one BibTeX entry = one ranking group
GROUP_COLUMNS = ENTRY_KEYS
CAND_COLUMN = "ref_arxiv_id"  # candidate reference of a row
LABEL_COLUMN = "label"  # 1 true reference, 0 not, empty = entry not labeled
SOURCE_COLUMN = "source"  # manual / auto
TOP_K = 5

# Never used as model features (includes member 2 bookkeeping columns to guard against leakage).
META_COLUMNS = {
    *ENTRY_KEYS, CAND_COLUMN, LABEL_COLUMN, SOURCE_COLUMN, "label_source", "label_status",
    "match_rule", "partition", "groundtruth_arxiv_id",
}
