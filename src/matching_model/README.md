# Matching model (Milestone 3, member 4)

Trains a ranker that, for every BibTeX entry, orders the crawled references of the same publication, evaluates it
with **MRR@5**, and writes the `predictions` table. Only classic tabular models are used (no LLM / pretrained model).

## Inputs (what members 2 and 3 hand over)

| what | file | notes |
| :--- | :--- | :--- |
| features (member 3) | `features.parquet` | one row per (BibTeX entry, candidate reference): `arxiv_id`, `citation_key`, `ref_arxiv_id` + numeric features. `null` = "no evidence" (e.g. no year to compare) and is kept as missing |
| labels (member 2) | `labeled_entries.parquet` **or** `manual_labels.parquet,auto_labels.parquet` | `arxiv_id`, `citation_key`, `label_status` (`matched`/`no_match`), `groundtruth_arxiv_id` [, `label_source`] |
| splits (member 2) | `publication_splits.parquet` / `.csv` (or a `{train, valid, test}` JSON) | `arxiv_id`, `partition` [, `label_source`] |
| bibtex (member 1) | `bibtex_clean.parquet` | only for `predict --bibtex`: entries without any candidate reference still get a row |

Labels are joined onto the features by `matching_model.common.attach_labels`, following `matching.md` (row-wise
matrix): every candidate row of a labeled entry is `1` when `label_status == matched` and
`ref_arxiv_id == groundtruth_arxiv_id`, otherwise `0` (all rows of a `no_match` entry are `0`); entries without a
label get **no** label and are skipped by training / evaluation. Pass `--labels` to every command below (or give the
features table its own `label` column). Column names live in `config.py`.

## Workflow (run from `src/`)

```bash
D=milestone3_feature_engineering
F=$D/output/features.parquet; S=$D/input/publication_splits.parquet
L=$D/input/manual_labels.parquet,$D/input/auto_labels.parquet     # or labeled_entries.parquet

# 1. which model? (default parameters, scored on VALID; train + valid are read, test is not)
python -m matching_model.tuning compare --features $F --splits $S --labels $L

# 2. iterate on features with ONE fixed model and watch the VALID MRR@5 (hgb is dependency-free)
python -m matching_model.train    --features $F --splits $S --labels $L --model hgb
python -m matching_model.evaluate --features $F --splits $S --labels $L --partition valid

# 3. tune the winner on VALID
python -m matching_model.tuning tune --features $F --splits $S --labels $L --model hgb --trials 30

# 4. final fit, ONE test run, predictions table (all train / valid / test publications, scored in batches)
python -m matching_model.train    --features $F --splits $S --labels $L --model hgb --params "$(jq -c .best.params models/best_params_hgb.json)"
python -m matching_model.evaluate --features $F --splits $S --labels $L --partition test --strict
python -m matching_model.predict  --features $F --splits $S --labels $L --bibtex $D/input/bibtex_clean.parquet \
    --strict --out ../data/output/predictions.parquet
```

Models: `logreg`, `rf`, `hgb` (sklearn), `lgbm`, `lgbm_ranker`, `xgb`, `xgb_ranker` (need `lightgbm` / `xgboost`;
missing ones are skipped by `compare`).

## Design decisions

* **Missing values are information.** Member 3 writes `null` when there is nothing to compare and `0` when a
  comparison found no match (`year_abs_diff == 0` means the *same year*, `null` means a year is missing). The matrix
  keeps `NaN`: `hgb`, `lgbm*`, `xgb*` read it natively, `logreg` / `rf` median-impute it inside their pipeline
  (fitted on train only). Nothing is silently turned into `0`.
* **Train is ~99.9% automatically labeled** (real corpus: ~15.9k auto vs 13 manual publications, ~18.8M candidate
  rows). By default all manual publications plus a seeded sample of **3,000 auto publications** are used
  (`--max-auto-pubs N`, `0` = all). valid / test are never sampled. Reports include `MRR@5_manual` and `MRR@5_auto`
  so a model that only learns the auto-labeler's rules shows up.
* **Memory.** Parquet filters are pushed down so only the requested publications are read, floats are `float32`,
  and `predict` scores 500 publications at a time.

## Rules the code enforces

* Training reads the `train` publications only; `tuning` reads train + valid; `test` is read only by
  `evaluate --partition test` and `predict`.
* MRR@5 follows the statement: every labeled entry counts, an entry whose true reference is not in the top 5 (or
  that has none, or is missing from `features.parquet`) scores 0 so the denominator $|Q|$ is never silently shrunk.
  The report also prints `MRR@5_oracle_ceiling` (the theoretical maximum = share of labeled entries with a true
  reference), `MRR@5_only_entries_with_true_reference`, `baseline_title_jaccard_MRR@5`, hit@1, hit@5, and the
  manual / auto split. Pass `--strict` on final `evaluate` / `predict` runs to abort immediately if any split
  publication or labeled entry is missing from `features.parquet`.
* `evaluate` writes `results/errors_<partition>.csv` (entries with a true reference that are not ranked first)
  for error analysis with member 3, and `results/feature_importance_<partition>.csv` (MRR@5 permutation importance
  per feature, skip with `--no-importance`).
* Every `compare`, `tune`, and `evaluate` run is automatically **appended** (never overwritten) to
  `<out-dir>/experiment_log.jsonl` and `experiment_log.csv` (tag runs with `--run-name`) so the full model and
  feature-selection history is preserved for the poster and report.
* `predict` writes `arxiv_id` (non-null), `partition` (dictionary: `train`/`valid`/`test`), `citation_key`
  (non-null), `groundtruth_arxiv_id` (nullable; from the label table), `cand_1..cand_5` (nullable strings) for every
  BibTeX entry of the train / valid / test publications, with an explicit Arrow schema.
