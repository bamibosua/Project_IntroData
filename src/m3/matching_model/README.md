# Matching Model (Milestone 3 — Stage 4)

Trains and evaluates classic tabular machine learning rankers to match each BibTeX entry of an arXiv publication against its crawled Semantic Scholar arXiv references within the same publication, reports **MRR@5**, runs ablation and robustness experiments, and writes `predictions.parquet` conforming to `matching.md`. **No LLMs or pretrained models are used.**

---

## Module Overview

| Module | Role |
| :--- | :--- |
| `config.py` | Column names, key definitions, `TOP_K = 5`, and `MAX_AUTO_TRAIN_PUBS = 3000`. |
| `common.py` | V2 feature loading (`E1`–`E7`), `Scorer` wrappers (`logreg`, `hgb`, `lgbm`, `lgbm_ranker`, `xgb`, `xgb_ranker`), `MRR@5` / `Hit@1` / `Hit@5` evaluation, coverage validation, permutation importance, and experiment logging. |
| `grid.py` | Full `models × feature sets (E1–E7)` grid search on `valid` only; ranks by `MRR@5`, `MRR@5_manual`, `valid_logloss`, `no_title_MRR@5`, `n_features`, and `fit_seconds`; saves `best_selection.json`. |
| `tuning.py` | Validation-only `compare`, `identifier-ablation` (4 identifier configurations on `E7`), and randomized hyperparameter search (`tune` -> `best_params_<model>.json`). Supports `--model auto` and `--feature-set auto`. |
| `train.py` | Fits a single matcher on labeled `train` publications only and saves `data/milestone3/models/matcher.joblib`. Supports `--model auto`, `--feature-set auto`, and `--params auto`. |
| `evaluate.py` | Evaluates a trained `matcher.joblib` on one partition (`valid` or `test`) with a single-feature title baseline, error log (`errors_<partition>.csv`), and `MRR@5` permutation importance. |
| `predict.py` | Batched inference (500 publications/chunk) over all `train` / `valid` / `test` entries from `entry_index.parquet`, outputting `predictions.parquet` with explicit Arrow schema. |
| `experiments.py` | Supplementary experiments anchored to the final `matcher.joblib`: (1) Missing-field stress matrix, (2) No-match rejection & confidence calibration, and (3) Weak-supervision / auto-label selection strategy. |
| `export_members.py` | Audits `predictions.parquet` (Arrow schema, non-null keys, uniqueness, per-partition metrics) and splits it into per-member files under `data/milestone3/predictions/by_member/<member>/predictions.parquet`. |

---

## Inputs (aligned with `src/m3/paths.py` and Stage 3 V2)

| Input | Default (`src/m3/paths.py`) | Notes |
| :--- | :--- | :--- |
| `--features` | latest completed `data/milestone3/features/run_*/` | V2 directory with `COMPLETE`, `entry_index.parquet`, and `features/{train,valid,test}_features.parquet` carrying `m3_feature_sets` (`E1`–`E7`, default `E6`) and pre-joined `label`. |
| `--splits` | `data/milestone3/labels/publication_splits.parquet` | `arxiv_id, partition [, label_source]` or `{train, valid, test}` JSON. |
| `--labels` | *(optional)* | Only needed when `--features` is a standalone file without a `label` column. |
| `--ownership` | `data/input/milestone1/id_ownership.csv` | Used by `export_members.py` to split `predictions.parquet` per team member. |

---

## End-to-End Workflow (run from repository root)

Every heavy step runs as an independent CLI process so OS memory is fully reclaimed between steps, and downstream steps automatically resolve `best_selection.json` and `best_params_<model>.json` via `auto` flags (explicit `--model`, `--feature-set`, and `--params` overrides remain fully supported).

```bash
# 1. Full 6 models x 7 feature sets (E1-E7) grid on VALID -> saves best_selection.json
python -m src.m3.matching_model.grid --strict

# 2. Identifier ablation & hyperparameter tuning on VALID -> saves best_params_<model>.json
python -m src.m3.matching_model.tuning identifier-ablation --model auto --strict
python -m src.m3.matching_model.tuning tune --model auto --feature-set auto --max-auto-pubs 1000 --trials 10 --strict

# 3. Train final model on TRAIN, evaluate strictly on VALID & TEST, write predictions.parquet
python -m src.m3.matching_model.train --model auto --feature-set auto --params auto
python -m src.m3.matching_model.evaluate --partition valid --strict --run-name final_valid
python -m src.m3.matching_model.evaluate --partition test --strict --run-name final_test
python -m src.m3.matching_model.predict --strict

# 4. Supplementary robustness, no-match rejection, and weak-supervision experiments on TEST
python -m src.m3.matching_model.experiments --partition test --strict

# 5. Audit predictions.parquet and export per-member Parquet files
python -m src.m3.matching_model.export_members
```

See also the identifier feature study in [../features/evaluate.md](../features/evaluate.md#6-ablation-cho-ba-feature-định-danh) and the Colab execution notebook in [../../pipeline_m3_colab.ipynb](../../pipeline_m3_colab.ipynb).

---

## Output Artifacts

- **`data/milestone3/models/matcher.joblib`**: Serialized final scorer, feature list, feature set name, tuned hyperparameters, and training metadata.
- **`data/milestone3/predictions/predictions.parquet`**: Merged submission table for all `train` / `valid` / `test` BibTeX entries (`arxiv_id`, `partition`, `citation_key`, `groundtruth_arxiv_id`, `cand_1..cand_5`).
- **`data/milestone3/predictions/by_member/<member>/predictions.parquet`**: Per-member splits preserving the exact Arrow schema (`partition` as `dictionary<int8, string>`).
- **`data/milestone3/predictions/tuning/`**: `full_grid_model_x_fset.csv`, `best_selection.json`, `model_comparison.csv`, `feature_ablation_<model>.csv`, `identifier_ablation.csv`, `best_params_<model>.json`, `experiment_log.csv`.
- **`data/milestone3/predictions/evaluation/`**: `mrr_valid.json`, `mrr_test.json`, `errors_valid.csv`, `errors_test.csv`, `feature_importance_valid.csv`, `feature_importance_test.csv`, `experiment_log.csv`.
- **`data/milestone3/predictions/extra/`**: `missing_field_stress_test.csv`, `nomatch_rejection_test.csv`, `auto_selection_study_test.csv`, `extra_experiments_test.json`.

---

## Key Guarantees

- **Strict split isolation (zero test leakage):** Grid search, identifier ablation, and hyperparameter tuning read only `train` and `valid`; `test` is evaluated only after the final model, feature set, and hyperparameters are frozen.
- **Native missingness (`NaN` in `float32`):** Missing evidence from Stage 3 stays `NaN` rather than being zero-filled (where `0` means exact year match or rank 0). Tree models (`hgb`, `lgbm*`, `xgb*`) split on `NaN` natively; `logreg` fits median imputation and scaling on `train` only.
- **Official `|Q|` denominator (matched entries only):** Following the instructor Q&A, `|Q|` counts only entries with a true `groundtruth_arxiv_id` (`no_match` entries are excluded from `|Q|`, while `matched` entries with 0 candidates remain in `|Q|` with `RR = 0`). `MRR@5_including_no_match` is logged alongside for reference.
- **Submission-ready Arrow schema:** `arxiv_id` (`string`, non-null), `partition` (`dictionary<int8, string>`, non-null), `citation_key` (`string`, non-null), `groundtruth_arxiv_id` (`string`, nullable), `cand_1..cand_5` (`string`, nullable). All BibTeX entries from `entry_index.parquet` are retained (entries with `< 5` candidates left-align from `cand_1` and pad trailing columns with `null`).

---

## Results Summary: Standard Evaluation vs. Supplementary Experiments

All metrics below are measured directly from the final run outputs (`final_xgb`, feature set `E5` with 25 features, `params = {n_estimators: 800, learning_rate: 0.1, max_depth: 7, subsample: 1.0, colsample_bytree: 0.8}`, trained on 12 manual + 3,000 sampled auto publications = 3,925,674 labeled pairs).

### 1. Standard Evaluation Run (`evaluate.py` & `predictions.parquet`)

| Partition | Pubs | Total Entries | Matched (`\|Q\|`) | `null` GT | No Cand | `final_xgb` MRR@5 | `final_xgb` Hit@1 | `final_xgb` Hit@5 | `title_char_trigram_dice` MRR@5 | `MRR@5_manual` | `MRR@5_auto` |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **train** *(predictions)* | 15,926 | 688,860 | 315,810 | 373,050 | 0 | **0.999931** | **0.999867** | **0.999997** | — | — | — |
| **valid** (`final_valid`) | 8 | 392 | 148 | 244 | 0 | **1.0000** | **1.0000** | **1.0000** | 1.0000 | 1.0000 (80) | 1.0000 (68) |
| **test** (`final_test`) | 8 | 477 | 231 | 246 | 0 | **1.0000** | **1.0000** | **1.0000** | 0.9500 (Hit@1: 0.9481) | 1.0000 (80) | 1.0000 (151) |
| **Total** (`predictions.parquet`) | **15,942** | **689,729** | **316,189** | **373,540** | **0** | — | — | — | — | — | — |

- On `test`, `final_xgb` achieves **0 ranking errors** out of 231 matched entries (`MRR@5 = 1.0000`, `Hit@1 = 1.0000`), outperforming the single-feature title baseline (`0.9500`) by **`+0.0500` MRR@5** (`+0.0519` Hit@1).
- Diagnostic `MRR@5_including_no_match`: `0.4654` on `valid` (148/318 labeled entries are matched) and `0.6095` on `test` (231/379 labeled entries are matched).
- Top native feature importances (`feature_importance_test.csv`): `title_char_trigram_dice` (`0.9490`), `title_similarity_rank` (`0.0159`), `title_word_bigram_jaccard` (`0.0096`), `arxiv_id_match` (`0.0087`), `title_token_containment` (`0.0073`), `author_surname_containment` (`0.0032`).

---

### 2. Model × Feature-Set Grid (`6 × 7 = 42` runs) & Identifier Ablation on `valid`

Every one of the 42 combinations in `full_grid_model_x_fset.csv` reaches `MRR@5 = 1.0000` (`MRR@5_manual = 1.0000`, `Hit@1 = 1.0000`) on clean validation data, so model and feature-set selection is governed by probability calibration (`valid_logloss`) and title-dropout stress (`no_title_MRR@5`):

| Feature Set | #Feat | `xgb` logloss | `hgb` logloss | `lgbm` logloss | `logreg` logloss | `xgb` `no_title` MRR@5 | `hgb` `no_title` MRR@5 | `lgbm` `no_title` MRR@5 | `logreg` `no_title` MRR@5 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `E1` | 31 | 0.000178 | 0.000330 | 0.000229 | 0.002963 | 1.0000 | 0.9966 | 0.9887 | 0.9966 |
| `E2` | 15 | 0.000313 | 0.000262 | 0.000077 | 0.001984 | 0.9966 | 0.9966 | 0.9966 | 0.9966 |
| `E3` | 19 | 0.000295 | 0.000178 | 0.000298 | 0.002337 | 1.0000 | 0.9966 | 0.9966 | 0.9932 |
| `E4` | 20 | 0.000472 | 0.000399 | 0.000234 | 0.002473 | 0.9966 | 1.0000 | 0.9932 | 0.9932 |
| **`E5` (selected)** | **25** | **0.000001** | 0.000005 | 0.000005 | 0.000797 | **0.9955** | 0.9966 | 1.0000 | 0.9932 |
| `E6` | 26 | 0.000001 | 0.000004 | 0.000007 | 0.000860 | 0.9932 | 0.9966 | 0.9966 | 0.9932 |
| `E7` | 27 | 0.000001 | 0.000005 | 0.000006 | 0.000827 | 0.9932 | 0.9966 | 0.9932 | 0.9932 |

- **Why `E5` over `E1`–`E4` and `E6`–`E7`:** Adding within-entry relative group features in `E5` drops `valid_logloss` by **>100×** for tree models (`0.000178–0.000472` -> `0.000001` for `xgb`), while keeping fewer features than `E6`/`E7` and higher `no_title_MRR@5` (`0.9955` vs `0.9932`). Pairwise rankers (`lgbm_ranker`, `xgb_ranker`) also hit `MRR@5 = 1.0000` (with `xgb_ranker` reaching `1.0000` `no_title_MRR@5` on `E5`–`E7`), but produce uncalibrated margin scores (`valid_logloss = N/A`).
- **Identifier ablation (`identifier_ablation.csv`, `xgb` on `E7`):** All four variants (`combined_only` 25 feat, `combined_doi` 26, `combined_eprint` 26, `all_three` 27; 1,504 `valid` pairs with eprint) produce identical validation results (`MRR@5 = 1.0000`, `Hit@1 = 1.0000`, `valid_logloss = 0.000001`), confirming that separate DOI/eprint columns add no gain over the leaner `E5` set.
- **Hyperparameter tuning (`best_params_xgb.json`, 9 unique trials on `E5`):** Further reduced `valid_logloss` to `0.000000` (`MRR@5 = 1.0000`).

---

### 3. Supplementary Experiments vs. Standard Run on `test` (`experiments.py`)

While the standard evaluation (`1_full_main`) saturates at `MRR@5 = 1.0000` for all ML models, the three supplementary stress/calibration/supervision experiments clearly differentiate model robustness and design choices:

#### EXP 1 — Missing-Field Stress Matrix (`missing_field_stress_test.csv`, MRR@5 on `test`)

| Scenario | `final_xgb` (native `NaN`) | `final_xgb_fillna0` (ablation) | `hgb` | `logreg` | `title_baseline` |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `1_full_main` *(standard run)* | **1.0000** | 1.0000 | 1.0000 | 1.0000 | 0.9500 |
| `2_no_id` | **1.0000** | 1.0000 | 1.0000 | 1.0000 | 0.9500 |
| `3_no_year` | **0.9978** | 0.9978 | 0.9978 | 0.9978 | 0.9500 |
| `4_no_authors` | **0.9856** | 0.9838 | 0.9838 | 0.9874 | 0.9500 |
| `5_no_title` | **0.9957** | 0.9957 | 0.9935 | 0.9978 | **0.0627** |
| `6_no_title_no_id` | **0.9719** | 0.9690 | 0.9643 | 0.9773 | **0.0627** |

- When titles are missing (`5_no_title`), the single-feature rule baseline collapses (`0.9500 -> 0.0627`), whereas `final_xgb` retains **`0.9957`** (`-0.0043`).
- Under simultaneous title + ID loss (`6_no_title_no_id`), preserving native `NaN` in `final_xgb` (`0.9719`) outperforms zero-filling (`final_xgb_fillna0`: `0.9690`, `+0.0029`) and `hgb` (`0.9643`, `+0.0076`).

#### EXP 2 — No-Match Rejection & Confidence Calibration (`nomatch_rejection_test.csv`, 231 matched vs. 148 no-match on `test`)

| Model | ROC-AUC | PR-AUC | Best F1 | Precision | Recall | Mean Top-1 (matched) | Mean Top-1 (no-match) | ΔF1 vs. baseline |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **`final_xgb`** | **0.9998** | **0.9998** | **0.9957** | 0.9957 | 0.9957 | **0.9878** | **0.0087** | **+0.0313** |
| `hgb` | 0.9998 | 0.9999 | 0.9978 | 0.9957 | 1.0000 | 0.9841 | 0.0051 | +0.0334 |
| `logreg` | 0.9995 | 0.9996 | 0.9935 | 0.9872 | 1.0000 | 0.9977 | 0.0591 | +0.0291 |
| `title_baseline` | 0.9547 | 0.9790 | 0.9644 | 0.9909 | 0.9394 | 0.8877 | -0.0109 | 0.0000 |

- `final_xgb` cleanly separates true matches (`mean top-1 = 0.9878`) from `no_match` entries (`0.0087`, ~7× tighter suppression than `logreg`'s `0.0591`), improving F1 by `+0.0313` over the title baseline.

#### EXP 3 — Weak-Supervision & Auto-Label Selection Strategy (`auto_selection_study_test.csv`, same `xgb` + `E5` on `test`)

| Training Regime | Manual Pubs | Auto Pubs | Train Rows | MRR@5 | `MRR@5_manual` | Hit@1 | `eval_logloss` | `no_title` MRR@5 | `no_title_no_id` MRR@5 | `nomatch_F1` |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `1_manual_only` | 12 | 0 | 6,960 | 0.9500 | 1.0000 | 0.9481 | 0.152976 | **0.0627** | **0.0627** | 0.9548 |
| `2_top10pct_auto` | 12 | 1,591 | 4,198,395 | 1.0000 | 1.0000 | 1.0000 | 0.001895 | **0.9978** | **0.9773** | 0.9893 |
| **`3_random_main` (`final_xgb`)** | **12** | **3,000** | **3,925,674** | **1.0000** | **1.0000** | **1.0000** | **0.000483** | 0.9957 | 0.9719 | **0.9957** |

- **Takeaway (Normal Run vs. Experiments):** Training on manual labels alone (`1_manual_only`) overfits to titles and collapses under title dropout (`0.0627`) with poor probability calibration (`logloss = 0.1530`). Adding weak auto-labels recovers full `1.0000` MRR@5 and `0.9957+` title-dropout resilience; compared with `2_top10pct_auto`, our default `3_random_main` sampling achieves **~4× lower test log-loss (`0.000483` vs. `0.001895`)** and **higher `nomatch_F1` (`0.9957` vs. `0.9893`)** because random sampling exposes the model to a broader distribution of `no_match` entries.

---

### 4. Key Findings & Overall Assessment

Synthesizing the standard evaluation run against the grid search, ablations, and stress experiments yields six main conclusions:

1. **Standard `MRR@5` saturates early — secondary metrics are essential:** All 42 `(model, feature_set)` combinations achieve `MRR@5 = 1.0000` on clean `valid`, and all 4 ML models achieve `1.0000` on clean `test`. Evaluating probability calibration (`log-loss`), missing-field degradation, and `no_match` rejection is what meaningfully differentiates models.
2. **Multi-signal tabular ML decisively outperforms single-feature title matching:** On `test`, `final_xgb` beats the `title_char_trigram_dice` rule baseline by **`+0.0500` MRR@5** (`1.0000` vs. `0.9500`) under normal conditions and by **`+0.9330` MRR@5** (`0.9957` vs. `0.0627`) when titles are missing, proving the model genuinely combines author, year, identifier, and relative-rank cues instead of relying solely on titles.
3. **Within-entry relative features (`E5`) are the biggest calibration driver, while split DOI/eprint features (`E6`/`E7`) are redundant:** Adding group-relative features in `E5` cuts `xgb` `valid_logloss` by **>100×** (`0.000178–0.000472` → `0.000001`). Both the 6×7 grid and `identifier-ablation` (`combined_only` vs. `combined_doi` / `combined_eprint` / `all_three`, all identical at `MRR@5 = 1.0000`, `valid_logloss = 0.000001`) confirm that `E5` (25 features) is the most parsimonious optimal set.
4. **Preserving native `NaN` improves robustness under severe metadata loss:** Under simultaneous title + ID dropout (`6_no_title_no_id`), `final_xgb` with native `NaN` handling (`0.9719`) beats zero-imputation (`final_xgb_fillna0`: `0.9690`) and `hgb` (`0.9643`), confirming that treating missing fields as `NaN` avoids semantic collisions with exact zero-difference or rank-0 values.
5. **High-confidence `no_match` rejection works cleanly alongside ranking:** Although `no_match` entries are excluded from the official `MRR@5` denominator `|Q|`, `final_xgb` separates `matched` from `no_match` with **ROC-AUC `0.9998`**, **PR-AUC `0.9998`**, and **F1 `0.9957`** (`mean top-1 = 0.9878` vs. `0.0087`), supporting reliable abstention/thresholding.
6. **Weak supervision (auto-labeled publications) is critical for generalization:** Training on the 12 manual publications alone (`1_manual_only`) memorizes title signals and fails catastrophically without titles (`0.0627`, `logloss = 0.1530`). Adding 3,000 randomly sampled auto-labeled publications (`3_random_main`) not only restores full `1.0000` MRR@5 and `0.9957` title-dropout resilience, but also achieves **~4× better test log-loss** and **higher `nomatch_F1`** than top-10% match-rate filtering (`2_top10pct_auto`) by preserving realistic `no_match` negative diversity.
7. **Scope & caveat:** Because splits are strictly publication-level and manual annotation covers 20 publications, `valid` and `test` contain 8 publications each (`148` and `231` matched entries, `318` and `379` labeled entries total). The `1.0000` clean `MRR@5` should therefore always be interpreted together with the stress-test, calibration, and `no_match` rejection results above.
