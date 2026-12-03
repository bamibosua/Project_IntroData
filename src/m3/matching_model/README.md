# Matching model (Milestone 3, member 4)

Trains a classic ML ranker that orders the crawled arXiv references of each BibTeX entry within the same
publication, evaluates it with **MRR@5**, logs every experiment + feature importance, and writes the
`predictions` table conforming to `matching.md`. No LLMs or pretrained models are used.

## Inputs (aligned with `src/m3/paths.py` and member 3 V2)

| input | default (`src/m3/paths.py`) | notes |
| :--- | :--- | :--- |
| `--features` | latest completed `data/milestone3/features/run_*/` | V2 directory with `COMPLETE`, `entry_index.parquet`, and `features/{train,valid,test}_features.parquet` carrying `m3_feature_sets` (`E1`–`E7` on new exports, default `E6` = 26 features) and pre-joined `label`. Single `.parquet`/`.csv`/`.jsonl` files are also supported. |
| `--splits` | `data/milestone3/labels/publication_splits.parquet` | `arxiv_id, partition [, label_source]` or `{train, valid, test}` JSON. |
| `--labels` | *(optional)* | Only needed when `--features` is a standalone file without a `label` column. |

## Workflow (run from repository root)

```powershell
# 1. Compare all installed models on VALID (train + valid only; test is never read)
python -m src.m3.matching_model.tuning compare --feature-set E6

# 2. Feature-set ablation (E1..E6) or custom exclusions on VALID
foreach ($exp in @("E1", "E2", "E3", "E4", "E5", "E6")) {
    python -m src.m3.matching_model.train    --feature-set $exp --model hgb --out "data/milestone3/predictions/models/$exp.joblib"
    python -m src.m3.matching_model.evaluate --model-file "data/milestone3/predictions/models/$exp.joblib" --partition valid --run-name $exp
}

# 3. Tune the winning model on VALID
python -m src.m3.matching_model.tuning tune --model hgb --feature-set E6 --trials 30

# 4. Final train, ONE test evaluation (--strict), and predictions.parquet
python -m src.m3.matching_model.train    --model hgb --feature-set E6 --params '{"learning_rate": 0.05}'
python -m src.m3.matching_model.evaluate --partition test --strict --run-name final_test
python -m src.m3.matching_model.predict  --strict
```

Run the identifier ablation on a feature export generated with eprint and archiveprefix:

```powershell
python -m src.m3.matching_model.tuning identifier-ablation --model hgb
```

This command measures the effect of adding DOI and eprint scores to the combined arXiv score.
It writes validation results to `identifier_ablation.csv` in the tuning output directory.
See the [identifier evaluation](../milestone3_feature_engineering/evaluate.md#6-ablation-cho-ba-feature-định-danh).

Models: `logreg`, `rf`, `hgb` (sklearn), `lgbm`, `lgbm_ranker`, `xgb`, `xgb_ranker` (missing optional packages are
skipped cleanly by `compare`).

## Key guarantees

* **Preserves missingness (`NaN` in `float32`):** Member 3 uses `null` for "no evidence" (not `0`, which means exact
  year match or beats rank 1 on `title_similarity_rank`). `hgb`/`lgbm*`/`xgb*` read `NaN` natively; `logreg`/`rf`
  median-impute inside their sklearn pipeline (fitted on `train` only).
* **Official `|Q|` denominator (matched entries only):** Per the instructor Q&A clarification, `|Q|` counts only
  matched entries (entries with a true reference; `no_match` entries are excluded from `|Q|`, while matched entries
  missing candidates score 0). Reports print `MRR@5`, `hit@1`, `hit@5`, `manual`/`auto` splits, a single-feature title
  baseline, and `MRR@5_including_no_match` for reference.
* **Full experiment audit trail:** `compare`, `tune`, and `evaluate` append every run to `experiment_log.jsonl` and
  `experiment_log.csv`; `evaluate` also writes `errors_<partition>.csv` and `feature_importance_<partition>.csv`
  (MRR@5 permutation importance; skip with `--no-importance`).
* **Submission-ready `predictions.parquet`:** Scored in 500-publication batches with explicit Arrow schema:
  `arxiv_id` (non-null string), `partition` (non-null dictionary), `citation_key` (non-null string),
  `groundtruth_arxiv_id` (nullable string), `cand_1..cand_5` (nullable strings).
