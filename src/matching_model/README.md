# Matching model (Milestone 3, member 4)

Trains a ranker that, for every BibTeX entry, orders the crawled references of the same publication, evaluates it
with **MRR@5**, and writes the `predictions` table. Only classic tabular models are used (no LLM / pretrained model).

## Input from members 2 and 3

`features` table (`.parquet` / `.jsonl` / `.csv`), **one row per (BibTeX entry, candidate reference)**:

| column | meaning |
| :--- | :--- |
| `arxiv_id`, `citation_key` | the BibTeX entry (one ranking group) |
| `ref_arxiv_id` | arXiv ID of the candidate reference of the same publication |
| `label` | `1` true reference, `0` not; **empty** when the entry is not labeled. A labeled entry with no true reference has `0` on all rows |
| every other numeric column | a model feature (similarities, year difference, ...) |
| `source` (optional) | `manual` / `auto`, for a per-source MRR report |

`--splits` accepts **member 2's `publication_splits.parquet` / `.csv`** (`arxiv_id, partition, label_source`) directly,
or a `{"train": [...], "valid": [...], "test": [...]}` JSON file. Column names live in `config.py`.

## Workflow (run from `src/`)

```bash
# 1. which model? (default parameters, scored on VALID)
python -m matching_model.tuning compare --features f.parquet --splits s.json

# 2. iterate on features with ONE fixed model and watch the VALID MRR@5 (hgb is dependency-free)
python -m matching_model.train    --features f.parquet --splits s.json --model hgb
python -m matching_model.evaluate --features f.parquet --splits s.json --partition valid

# 3. tune the winner on VALID
python -m matching_model.tuning tune --features f.parquet --splits s.json --model hgb --trials 30

# 4. final fit, ONE test run, predictions table
python -m matching_model.train    --features f.parquet --splits s.json --model hgb --params "$(jq -c .best.params models/best_params_hgb.json)"
python -m matching_model.evaluate --features f.parquet --splits s.json --partition test
python -m matching_model.predict  --features f.parquet --splits s.json --out data/output/predictions.parquet
```

Models: `logreg`, `rf`, `hgb` (sklearn), `lgbm`, `lgbm_ranker`, `xgb`, `xgb_ranker` (need `lightgbm` / `xgboost`;
missing ones are skipped by `compare`).

## Rules the code enforces

* Training uses the `train` publications only; tuning and feature decisions use `valid`; `test` is read only by
  `evaluate --partition test` and `predict`.
* MRR@5 follows the statement: every labeled entry counts, an entry whose true reference is not in the top 5 (or
  that has none) scores 0. The report also gives MRR over entries that have a true reference, hit@1, hit@5 and the
  manual / auto split.
* `evaluate` writes `results/errors_<partition>.csv` (entries not ranked first) for error analysis with member 3.
* `predict` writes `arxiv_id, partition, citation_key, groundtruth_arxiv_id, cand_1..cand_5` (flat strings,
  nullable) for the train / valid / test publications.
