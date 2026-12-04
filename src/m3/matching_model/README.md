# Matching Model (Milestone 3 - Stage 4)

This module trains and evaluates classic machine learning models to match each BibTeX entry of an arXiv paper with its arXiv references from Semantic Scholar (inside the same paper). It scores models with **MRR@5**, runs extra ablation and stress tests, and writes `predictions.parquet`. **No LLMs or pretrained models are used.**

---

## Module Overview

| Module | Main Role |
| :--- | :--- |
| `config.py` | Sets column names, key columns, TOP_K = 5, and MAX_AUTO_TRAIN_PUBS = 3000. |
| `common.py` | Loads Stage 3 feature sets (E1-E7), wraps the 6 models (logreg, hgb, lgbm, lgbm_ranker, xgb, xgb_ranker), computes MRR@5 / Hit@1 / Hit@5, checks data coverage, and logs runs. |
| `grid.py` | Runs all models x feature sets (E1-E7) on valid only, ranks them by MRR@5, MRR@5_manual, valid_logloss, no_title_MRR@5, n_features, and fit_seconds, and saves `best_selection.json`. |
| `tuning.py` | Runs compare, identifier-ablation (4 identifier settings on E7), and random hyperparameter search (tune -> `best_params_<model>.json`) on valid. Supports --model auto and --feature-set auto. |
| `train.py` | Trains one model on labeled train papers only and saves `data/milestone3/models/matcher.joblib`. Supports --model auto, --feature-set auto, and --params auto. |
| `evaluate.py` | Evaluates a saved `matcher.joblib` on valid or test, compares against a single-feature title baseline, and writes `errors_<partition>.csv` and `feature_importance_<partition>.csv`. |
| `predict.py` | Scores all train / valid / test entries in 500-paper batches from `entry_index.parquet` and writes `predictions.parquet` with the exact Arrow schema. |
| `experiments.py` | Runs 3 extra checks on the final `matcher.joblib`: (1) missing-field stress tests, (2) no_match rejection check, and (3) comparing auto-label training strategies. |

---

## Inputs (following `src/m3/paths.py` and Stage 3 features)

| Input | Default (`src/m3/paths.py`) | Notes |
| :--- | :--- | :--- |
| --features | latest completed data/milestone3/features/run_*/ | Stage 3 feature run folder with COMPLETE, `entry_index.parquet`, and `features/{train,valid,test}_features.parquet` (contains E1-E7 feature sets and label). |
| --splits | `data/milestone3/labels/publication_splits.parquet` | Paper-level split table (arxiv_id, partition [, label_source]) or {train, valid, test} JSON. |
| --labels | *(optional)* | Only needed if --features is a standalone file without a label column. |

---

## How to Run (from repository root)

Each step runs as its own Python command so RAM is freed cleanly between steps. Downstream steps read `best_selection.json` and `best_params_<model>.json` automatically using auto flags (you can still pass explicit --model, --feature-set, and --params values anytime).

```bash
# 1. Full 6 models x 7 feature sets (E1-E7) grid on VALID -> saves best_selection.json
python -m src.m3.matching_model.grid --strict

# 2. Identifier ablation & hyperparameter tuning on VALID -> saves best_params_<model>.json
python -m src.m3.matching_model.tuning identifier-ablation --model auto --strict
python -m src.m3.matching_model.tuning tune --model auto --feature-set auto --max-auto-pubs 1000 --trials 10 --strict

# 3. Train final model on TRAIN, evaluate on VALID & TEST, write predictions.parquet
python -m src.m3.matching_model.train --model auto --feature-set auto --params auto
python -m src.m3.matching_model.evaluate --partition valid --strict --run-name final_valid
python -m src.m3.matching_model.evaluate --partition test --strict --run-name final_test
python -m src.m3.matching_model.predict --strict

# 4. Run extra stress, no-match rejection, and auto-label experiments on TEST
python -m src.m3.matching_model.experiments --partition test --strict
```

See also the Stage 3 feature evaluation notes in [`../features/evaluate.md`](../features/evaluate.md) and the Colab notebook in [`../../pipeline_m3_colab.ipynb`](../../pipeline_m3_colab.ipynb).

---

## Output Files

- `data/milestone3/models/matcher.joblib`: Saved final model, feature list, feature set name, tuned parameters, and training info.
- `data/milestone3/predictions/predictions.parquet`: Final prediction table for all train / valid / test BibTeX entries (arxiv_id, partition, citation_key, groundtruth_arxiv_id, cand_1..cand_5).
- data/milestone3/predictions/tuning/: `full_grid_model_x_fset.csv`, `best_selection.json`, `model_comparison.csv`, `feature_ablation_<model>.csv`, `identifier_ablation.csv`, `best_params_<model>.json`, `experiment_log.csv`.
- data/milestone3/predictions/evaluation/: `mrr_valid.json`, `mrr_test.json`, `errors_valid.csv`, `errors_test.csv`, `feature_importance_valid.csv`, `feature_importance_test.csv`, `experiment_log.csv`.
- data/milestone3/predictions/extra/: `missing_field_stress_test.csv`, `nomatch_rejection_test.csv`, `auto_selection_study_test.csv`, `extra_experiments_test.json`.

---

## Key Rules Followed

- **No test leakage:** Grid search, identifier ablation, and tuning only read train and valid. Test is evaluated only after the final model, feature set, and parameters are fixed.
- **Keep missing values as NaN (float32):** Missing fields from Stage 3 stay NaN instead of being filled with 0 (because 0 can mean an exact year match or rank 0). Tree models (hgb, lgbm*, xgb*) handle NaN directly, while logreg fits median imputation and scaling on train only.
- **Official |Q| rule for MRR@5:** Following the instructor Q&A, |Q| counts only entries with a real groundtruth_arxiv_id (no_match entries are not counted in |Q|, while matched entries with 0 candidates still stay in |Q| with RR = 0). MRR@5_including_no_match is also saved for reference.
- **Exact Arrow schema:** arxiv_id (string, non-null), partition (dictionary<int8, string>, non-null), citation_key (string, non-null), groundtruth_arxiv_id (string, nullable), cand_1..cand_5 (string, nullable). Every BibTeX entry from `entry_index.parquet` is kept (entries with fewer than 5 candidates fill from cand_1 onward and leave remaining columns as null).

---

## Results Summary: Normal Run vs. Extra Experiments

All numbers below come directly from the final run (final_xgb, feature set E5 with 25 features, params = {n_estimators: 800, learning_rate: 0.1, max_depth: 7, subsample: 1.0, colsample_bytree: 0.8}, trained on 12 manual + 3,000 sampled auto papers = 3,925,674 labeled pairs).

### 1. Normal Evaluation Run (`evaluate.py` & `predictions.parquet`)

| Partition | Pubs | Total Entries | Matched (\|Q\|) | null GT | No Cand | final_xgb MRR@5 | final_xgb Hit@1 | final_xgb Hit@5 | title_char_trigram_dice MRR@5 | MRR@5_manual | MRR@5_auto |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **train** *(predictions)* | 15,926 | 688,860 | 315,810 | 373,050 | 0 | **0.999931** | **0.999867** | **0.999997** | - | - | - |
| **valid** (final_valid) | 8 | 392 | 148 | 244 | 0 | **1.0000** | **1.0000** | **1.0000** | 1.0000 | 1.0000 (80) | 1.0000 (68) |
| **test** (final_test) | 8 | 477 | 231 | 246 | 0 | **1.0000** | **1.0000** | **1.0000** | 0.9500 (Hit@1: 0.9481) | 1.0000 (80) | 1.0000 (151) |
| **Total** (`predictions.parquet`) | **15,942** | **689,729** | **316,189** | **373,540** | **0** | - | - | - | - | - | - |

- On test, final_xgb makes **0 errors** across 231 matched entries (MRR@5 = 1.0000, Hit@1 = 1.0000), beating the single-feature title baseline (0.9500) by **+0.0500 MRR@5** (+0.0519 Hit@1).
- For reference, MRR@5_including_no_match is 0.4654 on valid (148/318 labeled entries matched) and 0.6095 on test (231/379 labeled entries matched).
- Top native feature importances (`feature_importance_test.csv`): title_char_trigram_dice (0.9490), title_similarity_rank (0.0159), title_word_bigram_jaccard (0.0096), arxiv_id_match (0.0087), title_token_containment (0.0073), author_surname_containment (0.0032).

---

### 2. Model x Feature-Set Grid (6 x 7 = 42 runs) & Identifier Ablation on valid

All 42 combinations in `full_grid_model_x_fset.csv` reach MRR@5 = 1.0000 (MRR@5_manual = 1.0000, Hit@1 = 1.0000) on clean validation data. Therefore, the winner is chosen using valid_logloss (how confident and accurate the predicted probabilities are) and no_title_MRR@5 (score when titles are removed):

| Feature Set | #Feat | xgb logloss | hgb logloss | lgbm logloss | logreg logloss | xgb no_title MRR@5 | hgb no_title MRR@5 | lgbm no_title MRR@5 | logreg no_title MRR@5 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| E1 | 31 | 0.000178 | 0.000330 | 0.000229 | 0.002963 | 1.0000 | 0.9966 | 0.9887 | 0.9966 |
| E2 | 15 | 0.000313 | 0.000262 | 0.000077 | 0.001984 | 0.9966 | 0.9966 | 0.9966 | 0.9966 |
| E3 | 19 | 0.000295 | 0.000178 | 0.000298 | 0.002337 | 1.0000 | 0.9966 | 0.9966 | 0.9932 |
| E4 | 20 | 0.000472 | 0.000399 | 0.000234 | 0.002473 | 0.9966 | 1.0000 | 0.9932 | 0.9932 |
| **E5 (selected)** | **25** | **0.000001** | 0.000005 | 0.000005 | 0.000797 | **0.9955** | 0.9966 | 1.0000 | 0.9932 |
| E6 | 26 | 0.000001 | 0.000004 | 0.000007 | 0.000860 | 0.9932 | 0.9966 | 0.9966 | 0.9932 |
| E7 | 27 | 0.000001 | 0.000005 | 0.000006 | 0.000827 | 0.9932 | 0.9966 | 0.9932 | 0.9932 |

- **Why E5 won over E1-E4 and E6-E7:** Adding relative group features in E5 cuts valid_logloss by **more than 100x** for tree models (0.000178-0.000472 -> 0.000001 for xgb), while using fewer features than E6/E7 and getting higher no_title_MRR@5 (0.9955 vs 0.9932). Ranker models (lgbm_ranker, xgb_ranker) also reach MRR@5 = 1.0000 (with xgb_ranker getting 1.0000 no_title_MRR@5 on E5-E7), but they output raw ranking scores instead of probabilities (valid_logloss = N/A).
- **Identifier ablation (`identifier_ablation.csv`, xgb on E7):** All 4 variants (combined_only 25 feat, combined_doi 26, combined_eprint 26, all_three 27; 1,504 valid pairs with eprint) give the exact same result (MRR@5 = 1.0000, Hit@1 = 1.0000, valid_logloss = 0.000001). This shows extra DOI/eprint columns are not needed on top of E5.
- **Hyperparameter tuning (`best_params_xgb.json`, 9 unique trials on E5):** Lowered valid_logloss further to 0.000000 (MRR@5 = 1.0000).

---

### 3. Extra Experiments vs. Normal Run on test (`experiments.py`)

Because all ML models get 1.0000 on the normal test run (1_full_main), these 3 extra tests show how well each model holds up under harder conditions:

#### EXP 1 - Missing-Field Stress Test (`missing_field_stress_test.csv`, MRR@5 on test)

| Scenario | final_xgb (native NaN) | final_xgb_fillna0 (fill 0) | hgb | logreg | title_baseline |
| :--- | ---: | ---: | ---: | ---: | ---: |
| 1_full_main *(normal run)* | **1.0000** | 1.0000 | 1.0000 | 1.0000 | 0.9500 |
| 2_no_id | **1.0000** | 1.0000 | 1.0000 | 1.0000 | 0.9500 |
| 3_no_year | **0.9978** | 0.9978 | 0.9978 | 0.9978 | 0.9500 |
| 4_no_authors | **0.9856** | 0.9838 | 0.9838 | 0.9874 | 0.9500 |
| 5_no_title | **0.9957** | 0.9957 | 0.9935 | 0.9978 | **0.0627** |
| 6_no_title_no_id | **0.9719** | 0.9690 | 0.9643 | 0.9773 | **0.0627** |

- When titles are missing (5_no_title), the title baseline drops sharply (0.9500 -> 0.0627), while final_xgb stays at **0.9957** (-0.0043).
- When both titles and IDs are missing (6_no_title_no_id), keeping native NaN in final_xgb (0.9719) works better than filling missing values with 0 (final_xgb_fillna0: 0.9690) and beats hgb (0.9643).

#### EXP 2 - Separating matched vs. no_match (`nomatch_rejection_test.csv`, 231 matched vs. 148 no-match on test)

| Model | ROC-AUC | PR-AUC | Best F1 | Precision | Recall | Mean Top-1 (matched) | Mean Top-1 (no-match) | Delta F1 vs. baseline |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **final_xgb** | **0.9998** | **0.9998** | **0.9957** | 0.9957 | 0.9957 | **0.9878** | **0.0087** | **+0.0313** |
| hgb | 0.9998 | 0.9999 | 0.9978 | 0.9957 | 1.0000 | 0.9841 | 0.0051 | +0.0334 |
| logreg | 0.9995 | 0.9996 | 0.9935 | 0.9872 | 1.0000 | 0.9977 | 0.0591 | +0.0291 |
| title_baseline | 0.9547 | 0.9790 | 0.9644 | 0.9909 | 0.9394 | 0.8877 | -0.0109 | 0.0000 |

- final_xgb gives high top-1 scores to real matches (0.9878 on average) and very low scores to no_match entries (0.0087, about 7x lower than logreg's 0.0591), beating the title baseline by +0.0313 F1.

#### EXP 3 - Comparing Auto-Label Training Strategies (`auto_selection_study_test.csv`, same xgb + E5 on test)

| Training Setup | Manual Pubs | Auto Pubs | Train Rows | MRR@5 | MRR@5_manual | Hit@1 | eval_logloss | no_title MRR@5 | no_title_no_id MRR@5 | nomatch_F1 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1_manual_only | 12 | 0 | 6,960 | 0.9500 | 1.0000 | 0.9481 | 0.152976 | **0.0627** | **0.0627** | 0.9548 |
| 2_top10pct_auto | 12 | 1,591 | 4,198,395 | 1.0000 | 1.0000 | 1.0000 | 0.001895 | **0.9978** | **0.9773** | 0.9893 |
| **3_random_main (final_xgb)** | **12** | **3,000** | **3,925,674** | **1.0000** | **1.0000** | **1.0000** | **0.000483** | 0.9957 | 0.9719 | **0.9957** |

- **Takeaway:** Training on manual labels alone (1_manual_only) relies too much on titles and fails when titles are missing (0.0627, logloss = 0.1530). Adding auto-labeled papers brings MRR@5 back to 1.0000 and keeps no_title above 0.995. Compared with 2_top10pct_auto, our random sample (3_random_main) gets **~4x lower test log-loss (0.000483 vs. 0.001895)** and **higher nomatch_F1 (0.9957 vs. 0.9893)** because it sees a wider variety of no_match examples.

---

### 4. Main Takeaways

Comparing the normal evaluation with the grid search, ablations, and stress tests leads to these main takeaways:

1. **Normal MRR@5 hits 1.0 quickly, so extra checks matter:** All 42 runs on valid and all 4 ML models on test reach 1.0000. Checking log-loss, missing-field tests, and no_match rejection is what actually tells strong models apart.
2. **Combining multiple features clearly beats title matching alone:** On test, final_xgb beats title_char_trigram_dice by **+0.0500 MRR@5** normally (1.0000 vs. 0.9500) and by **+0.9330 MRR@5** when titles are missing (0.9957 vs. 0.0627). This confirms the model truly uses author, year, ID, and relative-rank features together.
3. **Relative group features (E5) give the biggest boost, while extra ID columns (E6/E7) add no gain:** Moving to E5 lowers xgb valid_logloss by **>100x** (0.000178-0.000472 -> 0.000001). Both the 6 x 7 grid and identifier-ablation confirm that E5 (25 features) is the cleanest and best choice.
4. **Keeping NaN works better than filling 0:** When both titles and IDs are removed (6_no_title_no_id), final_xgb with native NaN (0.9719) beats filling missing values with 0 (0.9690) and hgb (0.9643), because 0 conflicts with real values like exact year match (year_abs_diff = 0).
5. **The model also separates no_match entries reliably:** Even though no_match entries are excluded from MRR@5's |Q|, final_xgb reaches **ROC-AUC 0.9998**, **PR-AUC 0.9998**, and **F1 0.9957** (0.9878 vs. 0.0087 average top-1 score).
6. **Auto-labeled papers are essential for training:** Using only 12 manual papers (1_manual_only) overfits to titles and drops to 0.0627 when titles are removed. Adding 3,000 randomly sampled auto papers (3_random_main) fixes that and gives **~4x lower test log-loss** and **higher nomatch_F1** than selecting only the top 10% highest match-rate papers (2_top10pct_auto).
7. **Note on split size:** Because splits are strictly by paper and 20 papers were labeled manually, valid and test have 8 papers each (148 and 231 matched entries, 318 and 379 labeled entries total). The 1.0000 normal MRR@5 should therefore be read together with the stress tests, log-loss, and no_match results above.
