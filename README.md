<div align="center">

  <p align="center">
    <img src="https://img.shields.io/badge/HCMUS-FIT%20%7C%2024KHDL1-1b5e20?style=for-the-badge&logo=google-classroom&logoColor=white" alt="HCMUS 24KHDL1" height="34" />
    <img src="https://img.shields.io/badge/Course-Intro%20to%20Data%20Science-0056D2?style=for-the-badge&logo=bookstack&logoColor=white" alt="Intro to Data Science" height="34" />
  </p>

  <h1>Project IntroData — Scientific Paper Crawling, Parsing & Reference Matching</h1>
  <p>End-to-End arXiv Pipeline across Milestones 1–3</p>
  <p>VNUHCM – University of Science · Class 24KHDL1 (Group 7)</p>

</div>

---

## Team Members

| Full Name | Student ID |
| :--- | :--- |
| Trương Phan Minh Hằng | 24127033 |
| Nguyễn Trần Trọng Nhân | 24127092 |
| Nguyễn Vĩnh Nguyên | 24127470 |
| Huỳnh Thị Yến Vy | 24127594 |

---

## Contents & Repository Structure

- [1. Environment Setup](#1-environment-setup)
- [2. Code Execution](#2-code-execution)
  - [2.0 Mandatory `data/` Preparation Before Running Pipelines](#20-mandatory-data-preparation-before-running-pipelines)
  - [2.1 Milestone 1 — Crawling](#21-milestone-1--crawling)
  - [2.2 Milestone 2 — Parsing, Normalization & Deduplication](#22-milestone-2--parsing-normalization--deduplication)
  - [2.3 Milestone 3 — Reference Matching Pipeline](#23-milestone-3--reference-matching-pipeline)
  - [2.4 Final Hugging Face Dataset Submission](#24-final-hugging-face-dataset-submission)
- [3. Label Documentation](#3-label-documentation)
- [4. Feature Documentation (`src/m3/features/`)](#4-feature-documentation-srcm3features)
- [5. Matching Model & Evaluation Documentation (`src/m3/matching_model/`)](#5-matching-model--evaluation-documentation-srcm3matching_model)
- [6. Troubleshooting](#6-troubleshooting)

```text
Project_IntroData/
├── README.md                        # Environment setup, code execution, label, feature & model documentation
├── data/
│   ├── input/
│   │   └── milestone3/
│   │       └── manual_labeling/     # Pre-committed team manual ground-truth CSVs (MUST KEEP)
│   ├── milestone1/, milestone2/     # Pre-committed M1-M2 Jupyter Book measurements (clear before fresh runs)
│   └── output/                      # Legacy report measurement snapshots (clear before fresh runs)
└── src/
    ├── requirements.txt             # Unified Python dependencies (Milestones 1–3, CPU-only)
    ├── run_m1.py                    # Milestone 1 CLI orchestrator (discovery + source download + S2 references)
    ├── run_m2.py                    # Milestone 2 parallel CLI orchestrator (parse + cleanup + dedup)
    ├── pipeline_m1_colab.ipynb      # Milestone 1 Google Colab runner (local disk /content/Project_IntroData)
    ├── pipeline_m2_colab.ipynb      # Milestone 2 Google Colab runner (local disk /content/Project_IntroData)
    ├── pipeline_m3_colab.ipynb      # Milestone 3 Google Colab runner (local disk /content/Project_IntroData)
    ├── m1/                          # Milestone 1: entry_discovery/, downloader/, references_crawler/, paths.py, benchmark.py
    ├── m2/                          # Milestone 2: parsing/, cleanup_normalize/, reference_pipeline/, dedup_fulltext/, paths.py, benchmark.py
    └── m3/                          # Milestone 3: cleaning/, labeling/, features/, matching_model/, paths.py
```

**Related Sub-Module Guides:**
- **Milestone 2 — Reference Pipeline:** [`src/m2/reference_pipeline/README.md`](src/m2/reference_pipeline/README.md) · [`src/m2/cleanup_normalize/README.txt`](src/m2/cleanup_normalize/README.txt)
- **Milestone 3 — Cleaning & Feature Evaluation Notes:** [`src/m3/cleaning/README.txt`](src/m3/cleaning/README.txt) · [`src/m3/features/evaluate.md`](src/m3/features/evaluate.md)
- **Milestone 3 — Full Source Feature & Model Docs (merged in Sections 4–5 below):** [`src/m3/features/README.md`](src/m3/features/README.md) · [`src/m3/matching_model/README.md`](src/m3/matching_model/README.md)

---

## 1. Environment Setup

All three milestones run on a **CPU-only** Python environment (**Python 3.11+**, recommended **Python 3.12**) using standard classic text-processing and tabular ML libraries listed in [`src/requirements.txt`](src/requirements.txt). **No LLMs, external pretrained embeddings, or external knowledge APIs are used in Milestone 3.**

### Local Setup (from repository root `Project_IntroData/`)

**Windows PowerShell:**
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r src/requirements.txt
```

**Linux / macOS:**
```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r src/requirements.txt
```

### Google Colab Setup (Local Disk Only)

> **Important:** Always run all pipelines directly on **Google Colab's local disk** (`/content/Project_IntroData`) using a **CPU-only runtime** — **never** directly on mounted Google Drive (`/content/drive/...`). Running across tens of thousands of small versioned `.tex`/`.json` files on Drive causes severe I/O bottlenecks and sync failures. Archive or upload `/content/Project_IntroData/data` to Hugging Face or Google Drive only **after** a pipeline run finishes.

```python
!git clone https://github.com/bamibosua/Project_IntroData.git /content/Project_IntroData
%cd /content/Project_IntroData
# Clear pre-packaged M1-M2 Jupyter Book metrics before a fresh run (keep data/input/)
!rm -rf data/milestone1 data/milestone2 data/output
%pip install -r src/requirements.txt
```

*(Optional for Milestone 1)* To enable authenticated Semantic Scholar rate limits, add `S2_API_KEY` in Colab **Secrets** (enable **Notebook access**) or export `S2_API_KEY` locally; if omitted, `run_m1.py` automatically runs in unauthenticated mode.

---

## 2. Code Execution

### 2.0 Mandatory `data/` Preparation Before Running Pipelines

> **Read carefully before running any pipeline:**
> 1. **Clear pre-packaged M1–M2 Jupyter Book / report measurement outputs:** The companion Jupyter Book report only covers **Milestones 1 and 2** (Milestone 3 has no Jupyter Book report, so no `data/milestone3/` snapshot is pre-packaged in this repository). Before starting a fresh end-to-end run, you **must remove `data/milestone1/`, `data/milestone2/`, and legacy `data/output/`** so stale checkpoints or metrics do not interfere with pipeline execution.
> 2. **Keep `data/input/` intact (do NOT run `!rm -rf data` or `rm -rf data`):** The manual ground-truth label files required by Milestone 3 live in `data/input/milestone3/manual_labeling/` inside the repository. Deleting all of `data/` would wipe `data/input/milestone3/manual_labeling/` and break Milestone 3 labeling.

Run from `/content/Project_IntroData` (or the repository root locally) before a fresh run:

**Google Colab (from `/content/Project_IntroData`):**
```python
%cd /content/Project_IntroData
!rm -rf data/milestone1 data/milestone2 data/output
```

**Linux / macOS (from repo root):**
```bash
rm -rf data/milestone1 data/milestone2 data/output
```

**Windows PowerShell (from repo root):**
```powershell
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue data/milestone1, data/milestone2, data/output
```

Verify that `data/input/milestone3/manual_labeling/` still exists before continuing.

---

### 2.1 Milestone 1 — Crawling

- **Entry points:** [`src/pipeline_m1_colab.ipynb`](src/pipeline_m1_colab.ipynb) (Colab) or [`src/run_m1.py`](src/run_m1.py)
- **Assigned ID ranges:** Configured in [`src/m1/entry_discovery/team_ranges.json`](src/m1/entry_discovery/team_ranges.json).
- **What it does:** Discovers arXiv metadata and all revision versions (`v1..vN`), extracts `.tex`/`.bib` source archives (filtering out figure binaries while preserving LaTeX `figure` environments and `\includegraphics` lines), and crawls Semantic Scholar reference metadata per paper.
- **Outputs:** `data/input/milestone1/{group_ids.txt, id_ownership.csv, group_summary.json, papers_index.json}` and `data/milestone1/{discovery, papers, meta}`.

```python
# Google Colab (local disk) — omit %cd and leading ! when running locally from repo root
%cd /content/Project_IntroData
# Remove pre-packaged M1 Jupyter Book metrics if not already cleared (keep data/input/)
!rm -rf data/milestone1 data/output
!python src/run_m1.py
```

---

### 2.2 Milestone 2 — Parsing, Normalization & Deduplication

- **Entry points:** [`src/pipeline_m2_colab.ipynb`](src/pipeline_m2_colab.ipynb) (Colab) or [`src/run_m2.py`](src/run_m2.py)
- **What it does:** Runs all 4 stages in parallel per publication (`PARSE -> CLEANUP -> DEDUP_REF -> DEDUP_FULLTEXT`) over `data/milestone1/papers/<pub>/vN/` with crash-safe `_spool` checkpointing and deterministic sorted assembly.
- **Outputs:** `data/milestone2/parsed_structure/`, `data/milestone2/cleaned_structure/`, `data/milestone2/reference_output/{bibtex.jsonl, reference_statistics.json}`, `data/milestone2/dedup_fulltext/{elements.jsonl, hierarchy.jsonl, coverage.jsonl, dedup_summary.json}`, and `data/milestone2/meta/{benchmarks, logs, reference_reports}`.

```python
# Google Colab (local disk) — omit %cd and leading ! when running locally from repo root
%cd /content/Project_IntroData
# Remove pre-packaged M2 Jupyter Book metrics while keeping data/milestone1/ & data/input/
!rm -rf data/milestone2 data/output
# Default 2 workers (Colab CPU). Add --limit N --restart for a quick smoke test:
!python src/run_m2.py
```

---

### 2.3 Milestone 3 — Reference Matching Pipeline

- **Entry point:** [`src/pipeline_m3_colab.ipynb`](src/pipeline_m3_colab.ipynb)
- **Required inputs:** `data/input/milestone1/id_ownership.csv`, `data/input/milestone3/manual_labeling/`, `data/milestone1/`, and `data/milestone2/`.
- **Execution model (Colab Free 12.7 GB RAM safe):** Run all commands from `/content/Project_IntroData` on Google Colab (or the local repository root by omitting `%cd` and the `!` prefix). Each step runs as an independent child process (`!python ...`) so the OS reclaims RAM between stages, while `--model auto`, `--feature-set auto`, and `--params auto` automatically propagate the validation winner from Stage 4's grid search and tuning:

```python
%cd /content/Project_IntroData

# Stage 1: Clean M1-M2 data and export sharded Parquet tables (papers, references, elements, hierarchy, bibtex)
!python src/m3/cleaning/cleaning.py
!python src/m3/cleaning/verify_outputs.py

# Stage 2: Consolidate manual labels, run deterministic auto-labeling, validate quotas, and split by publication
!python -m src.m3.labeling.run_m3_labeling

# Stage 3: Build within-publication candidate pairs, entry_index.parquet, and E1-E7 feature sets
!python -m src.m3.features.run_feature_pipeline

# Stage 4: Validation 6x7 grid search, identifier ablation, and hyperparameter tuning (train + valid only)
!python -m src.m3.matching_model.grid --strict
!python -m src.m3.matching_model.tuning identifier-ablation --model auto --strict
!python -m src.m3.matching_model.tuning tune --model auto --feature-set auto --max-auto-pubs 1000 --trials 10 --strict

# Stage 4 (Final): Train final matcher, evaluate strictly on valid & test, write predictions.parquet, run stress tests
!python -m src.m3.matching_model.train --model auto --feature-set auto --params auto
!python -m src.m3.matching_model.evaluate --partition valid --strict --run-name final_valid
!python -m src.m3.matching_model.evaluate --partition test --strict --run-name final_test
!python -m src.m3.matching_model.predict --strict
!python -m src.m3.matching_model.experiments --partition test --strict
```

---

### 2.4 Final Hugging Face Dataset Submission

The group runs the shared M1–M3 pipeline and group-pooled `train`/`valid`/`test` split on the unified repository. For individual Hugging Face Dataset submission, each member filters the 6 standardized **sharded Parquet** tables to their assigned publications (`data/input/milestone1/id_ownership.csv`) under `data/<table>/*.parquet` with a YAML Dataset Card (`README.md`):

| Table | Source Milestone | Granularity & Key Columns |
| :--- | :--- | :--- |
| `papers` | Milestone 1 | Crawled paper metadata (`arxiv_id`, `title`, `authors`, `submission_date`, `revised_dates`, `venue`). |
| `references` | Milestone 1 | Crawled Semantic Scholar references keeping **arXiv-keyed references only** (`arxiv_id`, `ref_arxiv_id`, `ref_title`, `ref_authors`, `ref_submission_date`, `ref_s2_id`). |
| `elements` | Milestone 2 | Deduplicated full-text elements across all versions. |
| `hierarchy` | Milestone 2 | Per-version structural node-parent edges over `elements`. |
| `bibtex` | Milestone 2 | Deduplicated, standardized BibTeX citation entries per publication. |
| `predictions` | Milestone 3 | Ranked top-5 candidate predictions for split publications: `arxiv_id` (`string`, non-null), `partition` (`dictionary<int8, string>`: `train` \| `valid` \| `test`), `citation_key` (`string`, non-null), `groundtruth_arxiv_id` (`string`, nullable), `cand_1`..`cand_5` (`string`, nullable). |

---

## 3. Label Documentation

Milestone 3 resolves each standardized BibTeX entry `(arxiv_id, citation_key)` against the Semantic Scholar arXiv reference candidates `(arxiv_id, ref_arxiv_id)` **strictly within the same citing publication**.

### 3.1 Manual & Deterministic Automatic Labeling ([`src/m3/labeling/`](src/m3/labeling/run_m3_labeling.py))

1. **Manual Ground Truth ([`manual_labeling.py`](src/m3/labeling/manual_labeling.py)):**
   - Across $k = 4$ members, the group manually annotated **$5 \times 4 = 20$ publications** stored under `data/input/milestone3/manual_labeling/<Member>/labels.csv`, enforcing $\ge 20$ verified `matched` entries per publication and at least 100 matched pairs per member.
   - Each row is checked against `bibtex_clean.parquet` and `references_clean.parquet`; blank unreviewed statuses fail validation instead of silently defaulting to `no_match`. Manually labeled publications are **strictly excluded** from automatic labeling.

2. **Classic Deterministic Auto-Labeling ([`auto_labeling.py`](src/m3/labeling/auto_labeling.py)):**
   - Uses **pre-defined classic deterministic heuristics only** (never a trained ML model, avoiding circular evaluation), validated against the manual gold standard (`evaluate_on_manual`) before labeling all BibTeX entries in **15,922** remaining assigned publications (far above the $\ge 10\%$ floor):
     - **Tier 1 (`tier1_arxiv_id`):** Exact normalized base arXiv ID extracted unambiguously from BibTeX `url`, `doi` (`10.48550/arXiv.*`), `journal`, `title`, or `citation_key`.
     - **Tier 2 (`tier2_exact_title`):** Normalized exact title match (or long subtitle-prefix match $\ge 24$ chars, ratio $\ge 0.68$), verified by surname overlap and year compatibility with top-2 score margin $\ge 0.03$.
     - **Tier 3a (`tier3_fuzzy_multi_signal`):** Blended lexical title similarity (`SequenceMatcher` + token Jaccard/containment), surname alignment, and year compatibility (`combined >= 0.72`, `title_sim >= 0.62`, top-2 `margin >= 0.08` or `title_sim >= 0.90`), penalizing mismatched series part numbers (e.g., *Part I* vs. *Part II*).
     - **Tier 3b (Author–Year Fallback):** Strict surname containment ($\ge 0.80$), first-author match, year difference $\in [-1, 2]$, and margin $\ge 0.25$ when the BibTeX title is missing/corrupted. Entries matching no rule receive `label_status = "no_match"`.

### 3.2 Internal Label & Split Schemas (`data/milestone3/labels/`)

| Parquet File | Columns & Arrow Types | Purpose |
| :--- | :--- | :--- |
| `manual_labels.parquet` | `arxiv_id` (`string`), `citation_key` (`string`), `groundtruth_arxiv_id` (`string`, nullable), `label_status` (`matched` \| `no_match`), `note` (`string`, nullable) | Consolidated human-verified annotations across 20 publications. |
| `auto_labels.parquet` | `arxiv_id` (`string`), `citation_key` (`string`), `groundtruth_arxiv_id` (`string`, nullable), `label_status` (`matched` \| `no_match`), `match_rule` (`string`), `match_score` (`float32`) | Deterministic heuristic annotations across every entry of auto-labeled publications. |
| `labeled_entries.parquet` | `arxiv_id`, `citation_key`, `partition` (`train` \| `valid` \| `test`), `label_source` (`manual` \| `auto`), `label_status`, `groundtruth_arxiv_id`, `match_rule` | Unified entry-level ground truth joined with partition assignments. |
| `publication_splits.parquet` | `arxiv_id`, `partition`, `label_source`, `n_bibtex_entries`, `n_labeled_entries`, `n_matched`, `n_no_match`, `n_ref_candidates` | Group-pooled **publication-level** split (`seed = 42`, zero cross-entry leakage). |

### 3.3 Group-Pooled Publication Split ([`data_split.py`](src/m3/labeling/data_split.py))

Following the per-member split rule ($k = 4$ members $\implies k$ manual + $k$ auto publications in each evaluation split):
- **`valid`:** **8 publications** (4 manual + 4 automatic) — 392 BibTeX entries, 148 matched (`|Q|`).
- **`test`:** **8 publications** (4 manual + 4 automatic) — 477 BibTeX entries, 231 matched (`|Q|`).
- **`train`:** **15,926 remaining publications** (12 manual + 15,914 automatic; 688,860 entries, 315,810 matched). Final model training uses all 12 manual publications plus 3,000 randomly sampled auto publications (`3,925,674` labeled candidate pairs).

---

## 4. Feature Documentation (`src/m3/features/`)

Each row in `train_features.parquet`, `valid_features.parquet`, and `test_features.parquet` describes a candidate pair consisting of a BibTeX entry and a candidate arXiv reference from the **same citing publication** ($m \times n$ within-publication Cartesian product built in [`candidate_generation.py`](src/m3/features/candidate_generation.py)). The pipeline exports **39 feature columns** across sets `E1`–`E7` using [`build_features.py`](src/m3/features/build_features.py).

- **Missingness semantics (`NaN` in `float32`):** A `null` (`NaN`) value means the feature could not be calculated (missing metadata), whereas `0` indicates real dissimilarity, two conflicting valid IDs, an exact year match (`year_abs_diff = 0`), or an off flag.
- **No external knowledge:** `title_tfidf_cosine` fits its vocabulary and IDF weights **solely on unique normalized titles from `train`** and reuses them for `valid` and `test`.
- Further training-only AUC/coverage diagnostics and ablation plots are recorded in [`src/m3/features/evaluate.md`](src/m3/features/evaluate.md) and [`src/m3/features/README.md`](src/m3/features/README.md).

### 4.1 Feature Sets `E1`–`E7`

[`feature_selection.py`](src/m3/features/feature_selection.py) defines the columns in each set and writes those lists into Parquet schema metadata under `m3_feature_sets`.

| Set | Features | Composition & Rationale |
| --- | ---: | :--- |
| **E1** | 31 | Original baseline pairwise feature set used for comparison (includes redundant & diagnostic columns). |
| **E2** | 15 | Core subset: `E3` excluding `title_length_ratio`, `doi_match_ref_arxiv`, `year_signed_diff`, and `key_title_hint_match`. |
| **E3** | 19 | Pruned subset of `E1` after removing highly collinear/weak columns (`Spearman = 0.9803` on title Jaccard vs. containment, `0.9967` on `year_abs_diff_arxiv`, low-AUC initialism columns). |
| **E4** | 20 | `E3` plus corpus-fitted `title_tfidf_cosine`. |
| **E5** | 25 | `E3` plus six candidate-relative features (**selected by grid search for final model**). |
| **E6** | 26 | `E3` plus `title_tfidf_cosine` and six candidate-relative features (pipeline export default). |
| **E7** | 27 | `E6` plus `eprint_arxiv_id_match` (used for identifier ablation). |

#### Features by Set

Each row represents one feature column in the Parquet files (`✓` = included, `–` = excluded):

| Feature | Group | E1 | E2 | E3 | E4 | E5 | E6 | E7 |
| --- | --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `title_exact` | Title | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `title_token_jaccard` | Title | ✓ | – | – | – | – | – | – |
| `title_token_containment` | Title | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `title_char_trigram_dice` | Title | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `title_length_ratio` | Title | ✓ | – | ✓ | ✓ | ✓ | ✓ | ✓ |
| `title_word_bigram_jaccard` | Title | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `title_tfidf_cosine` | Title | – | – | – | ✓ | – | ✓ | ✓ |
| `author_surname_jaccard` | Authors | ✓ | – | – | – | – | – | – |
| `author_surname_containment` | Authors | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `first_author_match` | Authors | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `author_initials_overlap` | Authors | ✓ | – | – | – | – | – | – |
| `first_author_initials_match` | Authors | ✓ | – | – | – | – | – | – |
| `author_surname_order_overlap` | Authors | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `author_count_ratio` | Authors | ✓ | – | – | – | – | – | – |
| `author_initials_jaccard` | Authors | ✓ | – | – | – | – | – | – |
| `arxiv_id_match` | arXiv ID, DOI, and year | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `doi_match_ref_arxiv` | arXiv ID, DOI, and year | ✓ | – | ✓ | ✓ | ✓ | ✓ | ✓ |
| `eprint_arxiv_id_match` | arXiv ID, DOI, and year | – | – | – | – | – | – | ✓ |
| `bib_arxiv_id_ambiguous` | arXiv ID, DOI, and year | ✓ | – | – | – | – | – | – |
| `year_abs_diff` | arXiv ID, DOI, and year | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `year_signed_diff` | arXiv ID, DOI, and year | ✓ | – | ✓ | ✓ | ✓ | ✓ | ✓ |
| `year_within_one` | arXiv ID, DOI, and year | ✓ | – | – | – | – | – | – |
| `year_abs_diff_arxiv` | arXiv ID, DOI, and year | ✓ | – | – | – | – | – | – |
| `ref_year_conflict` | arXiv ID, DOI, and year | ✓ | – | – | – | – | – | – |
| `bib_year_from_doi` | arXiv ID, DOI, and year | ✓ | – | – | – | – | – | – |
| `ref_year_from_arxiv` | arXiv ID, DOI, and year | ✓ | – | – | – | – | – | – |
| `key_author_match` | Citation key hints | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `key_title_hint_match` | Citation key hints | ✓ | – | ✓ | ✓ | ✓ | ✓ | ✓ |
| `key_year_abs_diff` | Citation key hints | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `title_available` | Availability flags | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `authors_available` | Availability flags | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `years_available` | Availability flags | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `arxiv_id_available` | Availability flags | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `title_similarity_rank` | Candidate-relative features | – | – | – | – | ✓ | ✓ | ✓ |
| `author_similarity_rank` | Candidate-relative features | – | – | – | – | ✓ | ✓ | ✓ |
| `title_score_gap_to_best_other` | Candidate-relative features | – | – | – | – | ✓ | ✓ | ✓ |
| `author_score_gap_to_best_other` | Candidate-relative features | – | – | – | – | ✓ | ✓ | ✓ |
| `title_score_relative_mean` | Candidate-relative features | – | – | – | – | ✓ | ✓ | ✓ |
| `candidate_count` | Candidate-relative features | – | – | – | – | ✓ | ✓ | ✓ |
| **Total features** | | **31** | **15** | **19** | **20** | **25** | **26** | **27** |

### 4.2 Feature Calculations, Ideas & Limitations

#### Title
Title comparisons use normalized text. Normalization preserves Greek characters so `\alpha` and `α` match while `α` and `β` remain distinct.

| Feature | Calculation | Return value | Use and limitations |
| --- | --- | --- | --- |
| `title_exact` | Compares the full normalized title strings. | `1` if identical, `0` if different, and `null` if either title is missing. | Easy to interpret when titles are clean. A small wording difference reduces the score to `0`. |
| `title_token_jaccard` | Shared unique words divided by unique words across both titles. | `0` to `1` (`1` for identical word sets; `null` if empty). | Used in E1 (pruned after E1 due to `0.9803` Spearman correlation with containment). |
| `title_token_containment` | Shared unique words divided by size of smaller word set. | `0` to `1` (`1` when every word in smaller set appears in larger; `null` if empty). | Handles shortened BibTeX titles; paired with `title_length_ratio` to avoid false positives on short generic titles. |
| `title_char_trigram_dice` | Sørensen–Dice coefficient on sets of consecutive 3-character sequences (`2 × |T1 ∩ T2| / (|T1| + |T2|)`). | `0` to `1` (`null` if either title has `< 3` characters). | Tolerates minor typos and hyphenation differences; top single feature by native importance (`0.9490`). |
| `title_length_ratio` | Shorter normalized title length divided by longer length. | `(0, 1]` (`null` if either title is missing). | Captures truncation vs. unrelated length mismatches. |
| `title_word_bigram_jaccard` | Shared adjacent word pairs divided by distinct adjacent word pairs across both titles. | `0` to `1` (`null` if either title has `< 2` words). | Captures local word order missed by unigrams. |
| `title_tfidf_cosine` | Cosine similarity between title TF-IDF vectors fitted **only on `train` titles**. | `0` to `1` (`null` if either title has no word in `train` vocabulary). | Down-weights common academic words; `0.9915` manual train ROC-AUC (`64.84%` coverage). |

- *Shortened title example:* `Deep Learning` vs. `Deep Learning for Image Recognition` gives Jaccard `2/5 = 0.4` and containment `2/2 = 1.0`.
- *Spelling typo example:* `Learning` (6 trigrams) vs. `Learnig` (5 trigrams) shares 4 trigrams (`lea`, `ear`, `arn`, `rni`), giving Dice `2 × 4 / (6 + 5) ≈ 0.727`.

#### Authors

| Feature | Calculation | Return value | Use and limitations |
| --- | --- | --- | --- |
| `author_surname_jaccard` | Shared surnames divided by distinct surnames across both lists. | `0` to `1` (`null` if empty). | Penalized when BibTeX truncates collaborations with `et al.`. |
| `author_surname_containment` | Shared surnames divided by size of the smaller surname set. | `0` to `1` (`null` if empty). | Robust when BibTeX lists only leading authors (`et al.`). |
| `first_author_match` | Compares the first parsed surname from each list. | `1` if match, `0` if differ, `null` if unavailable. | Strong primary-author signal across citation styles. |
| `author_initials_overlap` | Surnames with ≥1 compatible given name / initial pair divided by smaller parsed surname group count. | `0` to `1` (`null` if unparseable). | E1 only (manual AUC `0.6801`; abbreviated middle names vary across sources). |
| `first_author_initials_match` | Compares first authors' surnames and given names / initials. | `1` / `0` / `null`. | E1 only (manual AUC `0.6638`; formatting differences cause misses). |
| `author_surname_order_overlap` | Surnames matching at identical positions divided by shorter list length (excluding `et al.`). | `0` to `1` (`null` if `< 2` surnames). | Uses positional author order (`0.596` positive vs. `0.029` negative manual mean). |
| `author_count_ratio` | Smaller count of parsed surnames divided by larger count. | `(0, 1]` / `null`. | E1 only (pruned after E1 due to `0.5929` manual AUC). |
| `author_initials_jaccard` | Compatible surname groups divided by union of surname groups. | `0` to `1` / `null`. | E1 only (`0.6808` manual AUC). |

#### arXiv ID, DOI, and Year
The BibTeX year uses `year` with arXiv DOI as fallback; the candidate year uses `ref_submission_date` with arXiv ID `YYMM` as fallback.

| Feature | Calculation | Return value | Use and limitations |
| --- | --- | --- | --- |
| `arxiv_id_match` | Compares unique arXiv ID extracted from BibTeX DOI/URL/journal/title/eprint (citation key fallback) with normalized `ref_arxiv_id`. | `1` / `0` / `null`. | Near-deterministic when present; becomes `null` if multiple conflicting BibTeX IDs appear. |
| `doi_match_ref_arxiv` | Compares ID extracted from `bib_doi` (`10.48550/arXiv.…`) with `ref_arxiv_id`. | `1` / `0` / `null`. | Captures official DataCite arXiv DOIs cleanly. |
| `eprint_arxiv_id_match` | Compares ID extracted from `bib_eprint` (`bib_archiveprefix = arXiv` or explicit ID) with `ref_arxiv_id`. | `1` / `0` / `null`. | Tested in E7 identifier ablation (`Spearman = 1.00` with `arxiv_id_match`). |
| `bib_arxiv_id_ambiguous` | Flags BibTeX entries yielding multiple distinct arXiv IDs. | `1` / `0`. | Diagnostic flag (`1` forces `arxiv_id_match = null`; kept in E1). |
| `year_abs_diff` | `|bib_year - ref_year|`. | Integer `>= 0` or `null`. | Allows 1–2 year lag between preprint and published venue. |
| `year_signed_diff` | `bib_year - ref_year`. | Signed integer or `null`. | Distinguishes normal forward publication lag (`>= 0`) from unlikely negative gaps. |
| `year_within_one` | Checks whether `|bib_year - ref_year| <= 1`. | `1` / `0` / `null`. | E1 only (redundant step transform for tree models). |
| `year_abs_diff_arxiv` | `|bib_year - year_from(ref_arxiv_id)|`. | Integer `>= 0` or `null`. | E1 only (`0.9967` Spearman correlation with `year_abs_diff`). |
| `ref_year_conflict` | Checks whether submission-date year differs from `ref_arxiv_id` year. | `1` / `0` / `null`. | E1 provenance diagnostic flag. |
| `bib_year_from_doi` | Tracks whether BibTeX year was inferred from arXiv DOI. | `1` / `0`. | E1 provenance flag. |
| `ref_year_from_arxiv` | Tracks whether candidate year came from `ref_arxiv_id`. | `1` / `0`. | E1 provenance flag. |

#### Citation Key Hints & Availability Flags

| Feature | Calculation | Return value | Use and limitations |
| --- | --- | --- | --- |
| `key_author_match` | Compares surname parsed from structured key (e.g., `smith2020deep`) with candidate's first author surname. | `1` / `0` / `null`. | Strong backup signal on terse `\bibitem` keys (`0.869` vs. `0.024` manual train mean). |
| `key_title_hint_match` | Looks for normalized keyword from citation key in normalized candidate title. | `1` / `0` / `null`. | Resolves same-author same-year collisions. |
| `key_year_abs_diff` | Absolute difference between 4-digit year in citation key and candidate year. | Integer `>= 0` or `null`. | Temporal fallback when BibTeX `year` is missing. |
| `title_available`, `authors_available`, `years_available`, `arxiv_id_available` | Non-null indicators confirming both sides contain usable values. | `1` / `0` (non-null `uint8`). | Disambiguates `NaN` missingness from zero similarity/difference. |

#### Candidate-Relative Features ([`relative_features.py`](src/m3/features/relative_features.py))
Computed across **all candidates of the same `(arxiv_id, citation_key)` entry** before joining labels or sampling rows:

| Feature | Calculation | Return value | Empirical Impact |
| --- | --- | --- | --- |
| `title_similarity_rank` | Descending rank of `title_char_trigram_dice` (ties share min rank: `1, 1, 3`). | Integer `>= 1` or `null`. | `0.9843` manual train ROC-AUC. |
| `author_similarity_rank` | Descending rank of `author_surname_containment` within entry. | Integer `>= 1` or `null`. | `0.8721` manual AUC at `94.82%` coverage. |
| `title_score_gap_to_best_other` | Candidate's trigram score minus highest competing candidate's trigram score. | Signed float (`0` if tied) or `null`. | Highest manual AUC (**`0.9984`**, auto `0.9998`); distinguishes clear winner (`0.95 vs. 0.35`) from ambiguity (`0.95 vs. 0.94`). |
| `author_score_gap_to_best_other` | Candidate's surname containment minus highest competing candidate's score. | Signed float or `null`. | Highest coverage-adjusted manual AUC (`0.9330` at `94.82%` coverage). |
| `title_score_relative_mean` | Candidate's trigram score minus mean candidate trigram score of the entry. | Signed float or `null`. | `0.9963` manual ROC-AUC. |
| `candidate_count` | Total arXiv candidate references for the citing publication. | Integer `>= 1` (0-candidate entries recorded in `entry_index.parquet`). | Calibrates difficulty / score expectation across pool sizes (`100%` coverage). |

### 4.3 Keys and Diagnostic Metadata

| Field | Value & Purpose |
| --- | --- |
| `arxiv_id`, `citation_key`, `ref_arxiv_id` | Composite candidate pair key identifying citing paper, BibTeX entry, and candidate reference. |
| `bib_cited_arxiv_id`, `bib_doi_arxiv_year` | Diagnostic trace fields showing unique extracted BibTeX arXiv ID and DOI-derived preprint year (`null` if unavailable). |

---

## 5. Matching Model & Evaluation Documentation (`src/m3/matching_model/`)

Trains and evaluates classic tabular ML rankers to match each BibTeX entry of an arXiv paper against its arXiv references from Semantic Scholar (inside the same paper), evaluates using **MRR@5**, runs ablation and robustness stress experiments, and exports `predictions.parquet`. **No LLMs or pretrained models are used.**

### 5.1 Module Overview & Key Guarantees

| Module | Main Role |
| :--- | :--- |
| [`config.py`](src/m3/matching_model/config.py) | Sets column names, key columns, `TOP_K = 5`, and `MAX_AUTO_TRAIN_PUBS = 3000`. |
| [`common.py`](src/m3/matching_model/common.py) | Loads Stage 3 feature sets (`E1`–`E7`), wraps the 6 models (`logreg`, `hgb`, `lgbm`, `lgbm_ranker`, `xgb`, `xgb_ranker`), computes `MRR@5` / `Hit@1` / `Hit@5`, checks data coverage, and logs runs. |
| [`grid.py`](src/m3/matching_model/grid.py) | Runs all `6 models × 7 feature sets (E1–E7)` on `valid` only, ranks by `MRR@5`, `MRR@5_manual`, `valid_logloss`, `no_title_MRR@5`, `n_features`, and `fit_seconds`, and saves `best_selection.json`. |
| [`tuning.py`](src/m3/matching_model/tuning.py) | Runs `compare`, `identifier-ablation` (4 identifier settings on `E7`), and hyperparameter search (`tune` $\to$ `best_params_<model>.json`) on `valid`. Supports `--model auto` and `--feature-set auto`. |
| [`train.py`](src/m3/matching_model/train.py) | Trains one model on labeled `train` papers only and saves `data/milestone3/models/matcher.joblib`. |
| [`evaluate.py`](src/m3/matching_model/evaluate.py) | Evaluates `matcher.joblib` on `valid` or `test`, compares against a single-feature title baseline, and writes `errors_<partition>.csv` and `feature_importance_<partition>.csv`. |
| [`predict.py`](src/m3/matching_model/predict.py) | Scores all `train` / `valid` / `test` entries in 500-paper batches from `entry_index.parquet` and writes `predictions.parquet`. |
| [`experiments.py`](src/m3/matching_model/experiments.py) | Runs 3 extra checks on `matcher.joblib`: (1) missing-field stress tests, (2) `no_match` rejection check, and (3) comparing auto-label training strategies. |

**Key Rules Followed:**
- **No test leakage:** Grid search, identifier ablation, and hyperparameter tuning read `train` and `valid` only. `test` is evaluated once after finalizing model, feature set, and parameters.
- **Preserve native `NaN` (`float32`):** Tree models (`hgb`, `lgbm*`, `xgb*`) split `NaN` natively, while `logreg` fits median imputation and scaling on `train` only.
- **Official `|Q|` denominator for `MRR@5`:** Following instructor clarification, $|Q|$ counts entries with a true `groundtruth_arxiv_id` (`matched` only; `no_match` entries are excluded from $|Q|$, while matched entries missing candidates still count in $|Q|$ with `RR = 0`). `MRR@5_including_no_match` is also reported for reference.
- **Output files:** `data/milestone3/models/matcher.joblib`, `data/milestone3/predictions/predictions.parquet`, `data/milestone3/predictions/{tuning,evaluation,extra}/`.

---

### 5.2 Results Summary: Normal Evaluation vs. Grid & Extra Experiments

All numbers below come directly from the final run (`final_xgb`, feature set **`E5`** with **25 features**, `params = {n_estimators: 800, learning_rate: 0.1, max_depth: 7, subsample: 1.0, colsample_bytree: 0.8}`, trained on **12 manual + 3,000 sampled auto papers = 3,925,674 labeled pairs**).

#### 1. Normal Evaluation Run (`evaluate.py` & `predictions.parquet`)

| Partition | Pubs | Total Entries | Matched (`\|Q\|`) | `null` GT | No Cand | `final_xgb` MRR@5 | `final_xgb` Hit@1 | `final_xgb` Hit@5 | `title_char_trigram_dice` MRR@5 | MRR@5 (manual) | MRR@5 (auto) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **train** *(predictions)* | 15,926 | 688,860 | 315,810 | 373,050 | 0 | **0.999931** | **0.999867** | **0.999997** | — | — | — |
| **valid** (`final_valid`) | 8 | 392 | 148 | 244 | 0 | **1.0000** | **1.0000** | **1.0000** | 1.0000 | 1.0000 (80) | 1.0000 (68) |
| **test** (`final_test`) | 8 | 477 | 231 | 246 | 0 | **1.0000** | **1.0000** | **1.0000** | 0.9500 *(Hit@1: 0.9481)* | 1.0000 (80) | 1.0000 (151) |
| **Total** (`predictions.parquet`) | **15,942** | **689,729** | **316,189** | **373,540** | **0** | — | — | — | — | — | — |

- On `test`, `final_xgb` makes **0 errors** across 231 matched entries (`MRR@5 = 1.0000`, `Hit@1 = 1.0000`), beating the single-feature title baseline (`0.9500`) by **`+0.0500` MRR@5** (`+0.0519` Hit@1).
- `MRR@5_including_no_match`: `0.4654` on `valid` (`148/318`) and `0.6095` on `test` (`231/379`).
- Top native feature importances (`feature_importance_test.csv`): `title_char_trigram_dice` (`0.9490`), `title_similarity_rank` (`0.0159`), `title_word_bigram_jaccard` (`0.0096`), `arxiv_id_match` (`0.0087`), `title_token_containment` (`0.0073`), `author_surname_containment` (`0.0032`).

#### 2. Model × Feature-Set Grid (`6 × 7 = 42` runs) & Identifier Ablation on `valid`

All 42 combinations in `full_grid_model_x_fset.csv` reach `MRR@5 = 1.0000` (`MRR@5_manual = 1.0000`, `Hit@1 = 1.0000`) on clean `valid`. Model selection therefore uses `valid_logloss` (probability calibration) and `no_title_MRR@5` (robustness when titles are removed):

| Feature Set | #Feat | `xgb` logloss | `hgb` logloss | `lgbm` logloss | `logreg` logloss | `xgb` no_title MRR@5 | `hgb` no_title MRR@5 | `lgbm` no_title MRR@5 | `logreg` no_title MRR@5 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| E1 | 31 | 0.000178 | 0.000330 | 0.000229 | 0.002963 | 1.0000 | 0.9966 | 0.9887 | 0.9966 |
| E2 | 15 | 0.000313 | 0.000262 | 0.000077 | 0.001984 | 0.9966 | 0.9966 | 0.9966 | 0.9966 |
| E3 | 19 | 0.000295 | 0.000178 | 0.000298 | 0.002337 | 1.0000 | 0.9966 | 0.9966 | 0.9932 |
| E4 | 20 | 0.000472 | 0.000399 | 0.000234 | 0.002473 | 0.9966 | 1.0000 | 0.9932 | 0.9932 |
| **E5 (selected)** | **25** | **0.000001** | 0.000005 | 0.000005 | 0.000797 | **0.9955** | 0.9966 | 1.0000 | 0.9932 |
| E6 | 26 | 0.000001 | 0.000004 | 0.000007 | 0.000860 | 0.9932 | 0.9966 | 0.9966 | 0.9932 |
| E7 | 27 | 0.000001 | 0.000005 | 0.000006 | 0.000827 | 0.9932 | 0.9966 | 0.9932 | 0.9932 |

- **Why E5 won over E1–E4 and E6–E7:** Adding relative group features in E5 cuts `valid_logloss` by **>100×** for tree models (`0.000178–0.000472` $\to$ `0.000001` for `xgb`), with fewer features and higher `no_title_MRR@5` than E6/E7 (`0.9955` vs. `0.9932`). Ranker models (`lgbm_ranker`, `xgb_ranker`) also reach `MRR@5 = 1.0000` (`xgb_ranker` reaches `1.0000` `no_title_MRR@5` on E5–E7), but output uncalibrated raw scores (`valid_logloss = N/A`).
- **Identifier ablation (`identifier_ablation.csv`, `xgb` on E7):** All 4 variants (`combined_only` 25, `combined_doi` 26, `combined_eprint` 26, `all_three` 27; 1,504 valid pairs with `eprint`) yield identical `MRR@5 = 1.0000`, `Hit@1 = 1.0000`, `valid_logloss = 0.000001`.
- **Hyperparameter tuning (`best_params_xgb.json`, 9 unique trials on E5):** Reduced `valid_logloss` further to `0.000000` (`MRR@5 = 1.0000`).

#### 3. Extra Experiments on `test` (`experiments.py`)

**EXP 1 — Missing-Field Stress Test (`missing_field_stress_test.csv`, MRR@5 on `test`)**

| Scenario | `final_xgb` (native NaN) | `final_xgb_fillna0` (fill 0) | `hgb` | `logreg` | `title_baseline` |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `1_full_main` *(normal run)* | **1.0000** | 1.0000 | 1.0000 | 1.0000 | 0.9500 |
| `2_no_id` | **1.0000** | 1.0000 | 1.0000 | 1.0000 | 0.9500 |
| `3_no_year` | **0.9978** | 0.9978 | 0.9978 | 0.9978 | 0.9500 |
| `4_no_authors` | **0.9856** | 0.9838 | 0.9838 | 0.9874 | 0.9500 |
| `5_no_title` | **0.9957** | 0.9957 | 0.9935 | 0.9978 | **0.0627** |
| `6_no_title_no_id` | **0.9719** | 0.9690 | 0.9643 | 0.9773 | **0.0627** |

**EXP 2 — Separating `matched` vs. `no_match` (`nomatch_rejection_test.csv`, 231 matched vs. 148 no-match on `test`)**

| Model | ROC-AUC | PR-AUC | Best F1 | Precision | Recall | Mean Top-1 (matched) | Mean Top-1 (no-match) | Delta F1 vs. baseline |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **`final_xgb`** | **0.9998** | **0.9998** | **0.9957** | 0.9957 | 0.9957 | **0.9878** | **0.0087** | **+0.0313** |
| `hgb` | 0.9998 | 0.9999 | 0.9978 | 0.9957 | 1.0000 | 0.9841 | 0.0051 | +0.0334 |
| `logreg` | 0.9995 | 0.9996 | 0.9935 | 0.9872 | 1.0000 | 0.9977 | 0.0591 | +0.0291 |
| `title_baseline` | 0.9547 | 0.9790 | 0.9644 | 0.9909 | 0.9394 | 0.8877 | -0.0109 | 0.0000 |

**EXP 3 — Auto-Label Training Strategies (`auto_selection_study_test.csv`, `xgb` + E5 on `test`)**

| Training Setup | Manual Pubs | Auto Pubs | Train Rows | MRR@5 | MRR@5_manual | Hit@1 | `eval_logloss` | `no_title` MRR@5 | `no_title_no_id` MRR@5 | `nomatch_F1` |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `1_manual_only` | 12 | 0 | 6,960 | 0.9500 | 1.0000 | 0.9481 | 0.152976 | **0.0627** | **0.0627** | 0.9548 |
| `2_top10pct_auto` | 12 | 1,591 | 4,198,395 | 1.0000 | 1.0000 | 1.0000 | 0.001895 | **0.9978** | **0.9773** | 0.9893 |
| **`3_random_main` (`final_xgb`)** | **12** | **3,000** | **3,925,674** | **1.0000** | **1.0000** | **1.0000** | **0.000483** | 0.9957 | 0.9719 | **0.9957** |

#### 4. Main Takeaways
1. **Normal MRR@5 hits 1.0 quickly, so extra checks matter:** All 42 grid runs on `valid` and all 4 ML models on `test` reach `1.0000`; `valid_logloss`, missing-field stress tests, and `no_match` rejection are what differentiate models.
2. **Multi-signal ML beats title-only matching decisively:** On `test`, `final_xgb` beats `title_char_trigram_dice` by **`+0.0500` MRR@5** normally (`1.0000` vs. `0.9500`) and by **`+0.9330` MRR@5** when titles are masked (`0.9957` vs. `0.0627`).
3. **Relative group features (`E5`) drive the biggest calibration boost while extra ID splits (`E6`/`E7`) add no gain:** Moving to `E5` reduces `xgb` `valid_logloss` by **>100×** (`0.000178–0.000472` $\to$ `0.000001`), and `identifier-ablation` confirms 25 features in `E5` are cleanest.
4. **Native `NaN` outperforms filling `0`:** Under `6_no_title_no_id`, `final_xgb` with native `NaN` (`0.9719`) beats `fillna(0)` (`0.9690`) and `hgb` (`0.9643`) by preserving semantic distinction from `year_abs_diff = 0` or rank ties.
5. **High-precision `no_match` separation:** Even outside `|Q|`, `final_xgb` achieves **ROC-AUC `0.9998`**, **PR-AUC `0.9998`**, and **Best F1 `0.9957`** (`0.9878` vs. `0.0087` mean top-1 probability).
6. **Auto-labeled papers are essential for generalization:** Manual-only training (`1_manual_only`) overfits to titles (`0.0627` under `5_no_title`), whereas 3,000 random auto publications (`3_random_main`) restore `1.0000` MRR@5 and achieve ~4× lower test log-loss than `2_top10pct_auto` by keeping negative `no_match` diversity.
7. **Note on split size:** Because splits are strictly publication-level over 20 manually annotated publications, `valid` and `test` have 8 publications each (`148` and `231` matched entries; `318` and `379` labeled entries total). Clean `1.0000` MRR@5 should therefore be read alongside the stress tests, log-loss, and `no_match` results above.

---

## 6. Troubleshooting

- **Missing packages (`ModuleNotFoundError`):** Install [`src/requirements.txt`](src/requirements.txt) in the active environment and run Milestone 3 commands from the repository root (`Project_IntroData/`) using `python -m src.m3.*`.
- **Stale outputs or collisions after cloning on Colab:** Run `!rm -rf data/milestone1 data/milestone2 data/output` in `/content/Project_IntroData` before a fresh M1–M3 run (or `!rm -rf data/milestone2 data/output` if starting from Milestone 2 in a fresh Colab runtime), while **never deleting `data/input/milestone3/manual_labeling/`**.
- **Slow I/O on Colab:** Always clone and run on Colab's local disk (`/content/Project_IntroData`), never directly inside `/content/drive/...`.
- **Colab Free RAM limits during M3:** Keep each `src.m3.*` stage as a separate `!python ...` subprocess call (as in [`src/pipeline_m3_colab.ipynb`](src/pipeline_m3_colab.ipynb)).
- **Version control hygiene:** Never commit `.env`, API keys (`S2_API_KEY`), virtual environments, downloaded corpus folders, or `.parquet`/`.joblib` artifacts to Git.
