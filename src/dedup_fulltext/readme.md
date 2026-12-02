# Full-Text Content Deduplication (`dedup_fulltext`)

Cross-version deduplication of hierarchical document elements for Milestone 2 (`src/parsing.md`). Reads cleaned per-version trees (`cleaned_nodes.json`) and produces a shared per-publication element store (`elements.jsonl`) and per-version tree edges (`hierarchy.jsonl`) ready for downstream Milestone 3 conversion to Parquet.

Uses the Python standard library only (`psutil` is an optional fallback for Windows peak RSS reporting).

---

## Module Structure

| File | Responsibility |
| :--- | :--- |
| `__main__.py` | Entry point for `python -m dedup_fulltext`. |
| `cli.py` | Argument parser and CLI runner (`build_parser`, `main`). |
| `loader.py` | Streams one publication at a time from a directory or `.zip` archive (`open_publications`). |
| `normalize.py` | Citation key rewriting (`rewrite_citations`), storage cleanup (`tidy_content`), and canonical comparison keys (`match_key`). |
| `engine.py` | Per-publication cross-version deduplication and hierarchy edge construction (`deduplicate_publication`). |
| `runner.py` | Batched shard execution, atomic checkpoint/resume, table assembly, and summary statistics (`run_deduplication`). |

---

## Input Layout

Accepts either a directory or a `.zip` file containing `<publication_key>/v<N>/cleaned_nodes.json`:

```text
cleaned_structure/
├── 2511-11709/
│   ├── v1/cleaned_nodes.json
│   └── v2/cleaned_nodes.json
└── 2511-11710/
    └── v1/cleaned_nodes.json
```

- By default (`runner.default_input()`), searches in order:
  1. `data/output/cleaned_structure`
  2. `data/input/cleaned_structure`
  3. `data/output/cleaned_structure.zip`
  4. `data/input/cleaned_structure.zip`
- Optional `--cite-map <path>`: accepts a per-paper directory or `.zip` containing `<pub>/cite_map.json` (e.g. `data/output/reference_output` or `reference_output.zip`, loaded lazily per publication), or a single global JSON `{ "<arxiv_id>": { "<old_key>": "<canonical_key>" } }`.

---

## Deduplication Flow & Rules

Versions of each publication are processed in ascending version order (`v1`, `v2`, ...):

1. **Empty & duplicate versions:**
   - Versions whose `status != "ok"` or that contain no non-document nodes are recorded as empty in `coverage.jsonl` (never skipped silently).
   - Duplicate version numbers within the same publication keep the first document and record `duplicate_skipped`.
2. **Document root & traversal order:**
   - Each version keeps its own `document` root (`<pub_key>#root<version>`).
   - Nodes are sorted by `m2_traversal_index` so `hierarchy.jsonl` rows preserve document sibling order.
3. **Citation key rewriting (`normalize.rewrite_citations`):**
   - Before matching, keys inside citation commands matching `CITE_CMD_RE` (`\cite`, `\citep`, `\citet`, `\citeyearpar`, `\citenum`, `\supercite`, `\footcite`, `\parencite`, `\textcite`, `\autocite`, `\nocite`, etc., excluding `\bibcite`) are renamed using `cite_key_map` and deduplicated within each command.
4. **Canonical matching (`normalize.match_key`):**
   - Whitespace is collapsed (and comma spacing inside `\cite{a,b}` is normalized).
   - **Prose (`heading`, `sentence`, etc.):** applies Unicode `NFKC` normalization and strips invisible characters when building the match key (`fold=True`), while keeping original characters in stored `content`.
   - **LaTeX-heavy kinds (`block_formula`, `figure`, `table`):** preserves line breaks in `content` (`keep_layout=True`) and disables `NFKC` folding (`fold=False`) so distinct math symbols are never merged.
   - Note: upstream cleanup stores tables as `kind="figure"` with `subtype="table"`; `effective_kind()` promotes them to `kind="table"`.
5. **Occurrence-indexed sharing (`engine.deduplicate_publication`):**
   - Within a single version, repeated identical texts remain distinct elements (a sentence appearing twice in `v1` stays two nodes in `v1`).
   - Across versions, the $k$-th occurrence of `(kind, match_key)` in version $v$ reuses the $k$-th `element_id` created for that key in earlier versions.
6. **Container compaction (`compact_containers=True` by default):**
   - `paragraph`, `list`, and `item` nodes that have child nodes resolve their children first (with cycle protection via `visiting`), store `content=""`, and match across versions by `(kind, tuple(child_element_ids))` instead of duplicating child text.
   - Pass `--keep-container-text` to store full text on container nodes as well.
7. **Hierarchy & cross-checks:**
   - Emits one `(arxiv_id, version, element_id, parent_id)` edge per non-root node.
   - Tracks `orphan_edges` (missing parent), `unknown_kinds`, and `leaf_mismatch_versions` (when node counts differ from `total_leaves` reported by cleanup).

---

## Running from CLI

Run from `src/` (with `PYTHONPATH` or `cd src`):

```bash
python -m dedup_fulltext [OPTIONS]
```

| Option | Default | Description |
| :--- | :--- | :--- |
| `--input PATH` | auto-detected | `cleaned_structure` directory or `.zip` archive. |
| `--output DIR` | `data/output/dedup_fulltext` | Output directory for tables and summary. |
| `--cite-map JSON` | `None` | Global `{arxiv_id: {old_key: unified_key}}` JSON. |
| `--limit N` | `None` | Process only the first `N` sorted publications; writes to `<output>/limit_<N>/` so full outputs are never overwritten. |
| `--batch-size N` | `500` | Publications per checkpoint shard. |
| `--restart` | `False` | Discard any existing `_shards/` checkpoint and start over. |
| `--keep-shards` | `False` | Keep `_shards/` after final concatenation. |
| `--keep-container-text` | `False` | Store full text on `paragraph`/`list`/`item` containers instead of compacting to `""`. |

Example:

```bash
python -m dedup_fulltext --input data/output/cleaned_structure --cite-map data/output/reference_output/cite_key.json --output data/output/dedup_fulltext
```

---

## Output Files

Written atomically into `--output` (or `<output>/limit_<N>/` when `--limit` is set):

- **`elements.jsonl`** — one row per distinct element across versions of a publication:
  `{"element_id": "2511-11709#s1", "arxiv_id": "2511.11709", "kind": "sentence", "content": "..."}`
- **`hierarchy.jsonl`** — one row per node-parent edge per version:
  `{"arxiv_id": "2511.11709", "version": 1, "element_id": "2511-11709#s1", "parent_id": "2511-11709#p1"}`
- **`coverage.jsonl`** — per-publication version inventory and reuse stats.
- **`dedup_summary.json`** — runtime, peak RSS, coverage totals, element/leaf counts before & after deduplication (all publications and multi-version `>= 2` subset), and output byte sizes (`elements` + `hierarchy` + `coverage`).

---

## Crash Safety & Resume

- Publications are processed in batches of `--batch-size` into `<output>/_shards/shard_XXXXX.{elements,hierarchy,coverage}.jsonl`.
- A shard is considered complete only after `shard_XXXXX.stats.json` is flushed and atomically replaced.
- Re-running the same command automatically skips publications already committed in valid shards (verifying `run_meta.json`, including `input`, `limit`, `cite_map_sha256`, and `compact_containers`); use `--restart` to reset.

---

## Notes & Scope

- **Milestone 3 Parquet conversion:** `hierarchy.jsonl` encodes sibling order through **row order** (there is no explicit `order` column). Preserve row order without shuffling or re-sorting by `element_id` when converting to sharded Parquet.
- **Multi-group citation commands:** `CITE_CMD_RE` rewrites keys in single-group commands (including optional `[...]` arguments) such as `\cite{...}` or `\citep[see][p.1]{a,b}`; multi-group biblatex commands like `\cites{a}{b}` only rewrite the first braced group.
- **Why within-version duplicates keep separate `element_id`s (`occurrence[key]`):** Merging two identical sentences inside the same version would produce duplicate `(arxiv_id, version, element_id, parent_id)` edges in `hierarchy.jsonl`, violating edge uniqueness and losing a repeated sentence upon tree reconstruction.
- **Container compaction trade-off (`compact_containers=True`):** Container nodes (`paragraph`, `list`, `item`) with children store `content=""` and match by `(kind, tuple(child_element_ids))` to cut `elements.jsonl` size roughly in half. If an earlier repeated sentence is deleted in a later version, shifting occurrence IDs on remaining repeated sentences can cause a parent container to allocate a new `element_id` (the tree remains valid; pass `--keep-container-text` if full container text is needed).
- **Document root exclusion in `nodes_before` / `nodes_after`:** Per-version `document` roots (`#root<v>`) are never deduplicated and are excluded from `nodes_before` and `nodes_after` counts in `dedup_summary.json`, so `len(elements.jsonl) == nodes_after + versions_with_elements`.

