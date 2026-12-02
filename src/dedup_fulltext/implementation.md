# Full-Text Content Deduplication (`src/dedup_fulltext`) — Highlights

Transforms cleaned per-version document trees (`cleaned_nodes.json`) from Milestone 2 into a shared cross-version element store (`elements.jsonl`), per-version parent-child edge table (`hierarchy.jsonl`), and coverage audit (`coverage.jsonl`) using **only the Python standard library** (`psutil` optional on Windows for peak RSS).

> For the full technical walkthrough (streaming architecture, normalization & matching rules, edge-case table, audit schemas, and trade-offs), see [implementation.ipynb](implementation.ipynb).

## Module Map

| File | Responsibility |
| :--- | :--- |
| `cli.py` / `__main__.py` | CLI flags (`--input`, `--output`, `--cite-map`, `--limit`, `--batch-size`, `--restart`, `--keep-shards`, `--keep-container-text`). |
| `loader.py` | Lazy publication-at-a-time streaming from folders or `.zip` (`open_publications`) and lazy citation-map lookup (`CiteMapStore`). |
| `normalize.py` | Citation key rewriting (`rewrite_citations`), kind-aware storage cleanup (`tidy_content`), and canonical match keys (`match_key`). |
| `engine.py` | Cross-version occurrence-indexed element resolution, bottom-up container compaction, cycle protection, and hierarchy construction (`deduplicate_publication`). |
| `runner.py` | Sharded checkpoint/resume (`_ShardWriter`), config-guarded `run_meta.json`, atomic table assembly (`_concat`), and `dedup_summary.json` metrics. |

## Key Engineering Highlights

- **Exact Tree Reconstruction via Occurrence Indexing (`occurrence[key]`):** Shares elements strictly *across* versions (matching the $k$-th occurrence in version $v$ to the $k$-th in earlier versions), preventing duplicate `(arxiv_id, version, element_id, parent_id)` primary keys when identical sentences repeat within a version.
- **Zero-Order-Column Sibling Preservation:** Sorts nodes by `m2_traversal_index` and streams edges sequentially so sibling order is preserved purely via row order in `hierarchy.jsonl`.
- **Citation Rewriting + Kind-Aware Normalization:** Rewrites deprecated citation keys via `CITE_CMD_RE` (excluding `\bibcite`) before matching; applies Unicode `NFKC` folding to prose while setting `fold=False` and `keep_layout=True` on `RAW_KINDS` (`block_formula`, `figure`, `table`) so distinct math symbols are never conflated.
- **Bottom-Up Container Compaction (`compact_containers=True`):** Matches `paragraph`/`list`/`item` containers by their resolved tuple of child `element_id`s and stores `content=""`, roughly halving `elements.jsonl` size without losing text (all text lives in leaf nodes).
- **Flat-Memory Streaming & Lazy `CiteMapStore`:** Streams one publication at a time from directories or `.zip` archives (`cleaned_structure` and `reference_output`), keeping peak RSS ~300 MB across 20,000 publications (~43% node reduction on multi-version papers).
- **Crash-Safe Sharded Resume:** Writes 500-publication shards atomically (`tmp` + `fsync` + `os.replace`, committing `.stats.json` last) and validates `run_meta.json` (`input`, `limit`, `cite_map_sha256`, `compact_containers`) before resuming.

## Quick Usage

```bash
# Standalone full run with per-paper cite maps (directory or .zip)
python -m src.dedup_fulltext \
    --input data/output/cleaned_structure \
    --cite-map data/output/reference_output \
    --output data/output/dedup_fulltext
```
