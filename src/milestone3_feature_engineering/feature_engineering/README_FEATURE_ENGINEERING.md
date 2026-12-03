# Milestone 3 — Người 3: Candidate Generation & Feature Engineering

## Cài đặt và chạy

Chạy từ thư mục gốc của repo. Có thể chọn thư mục khác bằng `--input` và `--output`.

```powershell
python -m pip install -r .\src\requirements.txt
python -X utf8 .\src\milestone3_feature_engineering\main.py
```

```powershell
python -m unittest src.milestone3_feature_engineering.feature_engineering.test_pipeline -v
```

## Input contract

Cleaning and labeling write into the shared `data/milestone3/cleaned` and `data/milestone3/labels` folders. Run `python -m src.run_milestone3` for the complete chain.

| File | Required columns |
|---|---|
| bibtex_clean.parquet | arxiv_id, citation_key, title, authors (list of strings), year, doi, journal, url |
| references_clean.parquet | arxiv_id, ref_arxiv_id (or reference_arxiv_id), ref_title, ref_authors (list of strings), ref_submission_date |
| manual_labels.parquet | arxiv_id, citation_key, groundtruth_arxiv_id, label_status |
| auto_labels.parquet | same as manual |
| publication_splits.parquet | arxiv_id, partition (train/valid/test) |

Ground truth aliases are supported: ground_truth_arxiv_id, ground_truth, matched_arxiv_id, target_arxiv_id, ref_arxiv_id, reference_arxiv_id. Status alias: status. Expected statuses are matched/no_match/unlabeled (some spelling aliases supported). IDs must be strings; duplicates or conflicting records are errors, not silently dropped. If a label file has no status column and contains null target IDs, the program refuses to guess. Only use `--null-means-no-match` after Person 2 confirms that every explicit null target record means reviewed no-match. Entries absent from both label files stay unlabeled. Manual and automatic publication pools must be disjoint, selected in splits, and every entry in an automatic publication must have a definitive label. If the actual label schema differs, adjust `clean_labels` in candidate_generation.py after inspecting it. `papers_clean.parquet` is not required by this pipeline.

## Output

Each run creates a separate data/milestone3/features/run_TIMESTAMP/ directory. Use only a directory containing COMPLETE. Do not pick an old default file by mistake.

- `candidate_pairs_clean.parquet`: complete within-publication Cartesian pairs; metadata only.
- `entry_index.parquet`: one row per selected BibTeX entry, including entries without candidates, label status, ground truth and partition.
- `features/train_features.parquet`, `features/valid_features.parquet`, `features/test_features.parquet`: three keys, 39 numeric feature columns for experiments, two diagnostic columns, partition, ground truth, label status/source, label. All candidates preserved, including unlabeled rows. Scores use float32, flags use uint8, and year differences use int16. Missing evidence stays null.
- `feature.parquet` is a readable snapshot of the latest completed feature batch while the run is active. It becomes the full combined table after feature generation. If an editor locks the preview during the final update, the complete table is saved as `feature_complete.parquet`.
- The Parquet schema stores the feature sets E1–E7. The model defaults to E6 with 26 columns. See [the evaluation report](../evaluate.md) for the new feature definitions and results.
- `pipeline_statistics.json`: candidate totals, label counts, split sizes, entry counts.
- `analysis/`: training-only class distribution, coverage by class, ROC-AUC, combined AUC/coverage plots, null and zero counts, class means, manual correlation, and the initials mismatch audit. Manual and automatic labels analyzed separately. AUC not computed for flags without a clear direction or features without both classes.

Phân tích đọc Parquet theo lô. Báo cáo giữ toàn bộ cặp train gán nhãn thủ công và lấy mẫu tối đa 200.000 cặp tự động với seed cố định. Số dòng `null`, số dòng bằng `0`, điểm trung bình và AUC ghi rõ quy mô mẫu qua `n_analyzed`. `class_distribution.csv` và `pipeline_statistics.json` ghi số đếm chính xác trên toàn bộ dữ liệu tương ứng.

## Handover to Person 4

Có thể truyền trực tiếp thư mục `run_*` có file `COMPLETE` vào bộ model. Các lệnh dưới đây chạy từ thư mục gốc của repo.

```powershell
$m3FeatureRun = ".\data\milestone3\features\run_..."
$m3Splits = ".\data\milestone3\labels\publication_splits.parquet"
python -m src.matching_model.train --features $m3FeatureRun --splits $m3Splits
python -m src.matching_model.evaluate --features $m3FeatureRun --splits $m3Splits --partition valid
```

```python
from pathlib import Path
from src.matching_model.common import feature_columns, load_feature_data

run = Path('data/milestone3/features/run_...')
train = load_feature_data(run, ('train',))
cols = feature_columns(train)
train_labeled = train[train.label.notna()]
X_train = train_labeled[cols]
y_train = train_labeled.label.astype('int8')
valid = load_feature_data(run, ('valid',))
X_valid_all = valid[cols]  # rank all candidates; evaluate labeled entries using entry_index
```

Do not drop unlabeled rows from predictions. Do not use groundtruth_arxiv_id, label_source, partition, IDs as X. Imputation/scaling and class weights are fit only on train. Keep `entry_index` to include no-candidate entries in predictions and MRR denominator. Use validation for selection and never tune on test. To test features, compare the same model/splits with title, then +authors, +year, +identifiers, +availability, +citation key; also run leave-one-group-out. Inspect manual labels separately because auto labels may repeat feature-generation rules. No measured MRR is claimed here.

## Original feature glossary (E1, 31 features)

| Feature | Meaning / rationale | Limitation |
|---|---|---|
| title_exact | equality after normalization | formatting/errors reduce recall |
| title_token_jaccard | shared unique words / union | ignores order |
| title_token_containment | shared words / smaller set | short generic title may score 1 |
| title_char_trigram_dice | 2× shared character triples / total | short titles unavailable; similar topic can score high |
| title_length_ratio | shorter / longer normalized title length | equal lengths do not imply match |
| title_word_bigram_jaccard | Jaccard of consecutive word pairs | sensitive to order and truncation |
| author_surname_jaccard | shared family names / union | common surnames collide |
| author_surname_containment | shared / smaller surname set | one name can yield 1 |
| first_author_match | equality of first parsed family names | author order/name parsing may differ |
| author_initials_overlap | compatible surname groups / smaller group count | not person identity; repeated surnames collapsed |
| first_author_initials_match | first family + compatible given names | initials and missing middle names can collide |
| author_surname_order_overlap | fraction of surnames matching at the same positions | requires two surnames per side |
| author_count_ratio | smaller / larger parsed list length | lists may be intentionally truncated |
| author_initials_jaccard | compatible surname groups / union count | related to surname Jaccard |
| arxiv_id_match | unique extracted ID equals reference ID | extraction may fail; no signal for ordinary DOI |
| doi_match_ref_arxiv | arXiv ID encoded in BibTeX DOI equals candidate ID | no DOI-DOI comparison; overlaps with arxiv_id_match |
| eprint_arxiv_id_match | arXiv ID from the BibTeX eprint equals the candidate ID | null without usable arXiv evidence; used in E7 |
| bib_arxiv_id_ambiguous | multiple conflicting IDs from identifier fields | entry-level diagnostic, not direct ranking signal |
| year_abs_diff | absolute BibTeX year minus reference date year (ID fallback) | preprint/publication dates differ |
| year_signed_diff | signed year difference | no universal monotone direction |
| year_within_one | absolute gap <= 1 | redundant transform for trees |
| year_abs_diff_arxiv | gap to year encoded in ref ID | not formal publication year |
| ref_year_conflict | date year differs from ID year | diagnostic, not proof of error |
| bib_year_from_doi | missing year filled from arXiv DOI | only for arXiv DOI |
| ref_year_from_arxiv | date missing, year inferred from ID | provenance only |
| key_author_match | conservative authorYYYYkeyword hint vs first surname | key conventions vary |
| key_title_hint_match | hint occurs as a whole word or phrase in the title | misses abbreviations/compound hints |
| key_year_abs_diff | year in structured key vs reference year | key year not verified |
| title_available | both titles usable | availability, not similarity |
| authors_available | both surname sets usable | availability, not similarity |
| years_available | both years usable | availability, not similarity |
| arxiv_id_available | both IDs usable | availability, not similarity |

Titles and author names use the shared project normalization. Scientific symbols can affect text scores. A citation key that looks like an arXiv ID is a fallback when the BibTeX metadata supplies no ID. The [feature glossary](../README.md) documents output types and the sample audit.
