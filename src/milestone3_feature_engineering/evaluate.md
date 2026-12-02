# Đánh giá Feature Engineering M3

## 1. Bộ feature V2

Mỗi dòng mô tả một cặp giữa mục BibTeX và một reference ứng viên của cùng paper. E6 là bộ mặc định gồm **26 cột**. Các Parquet split lưu thêm 12 cột E1 để chạy đối chứng trên cùng cặp ứng viên và nhãn. Danh sách E1–E6 nằm trong metadata Parquet và được quản lý trong [feature_selection.py](feature_engineering/feature_selection.py).

| Nhóm | Các cột E6 |
| --- | --- |
| Tiêu đề (6) | `title_exact`, `title_token_containment`, `title_char_trigram_dice`, `title_length_ratio`, `title_word_bigram_jaccard`, `title_tfidf_cosine` |
| Tác giả (3) | `author_surname_containment`, `first_author_match`, `author_surname_order_overlap` |
| Định danh (2) | `arxiv_id_match`, `doi_match_ref_arxiv` |
| Năm (2) | `year_abs_diff`, `year_signed_diff` |
| Citation key (3) | `key_author_match`, `key_title_hint_match`, `key_year_abs_diff` |
| Cờ dữ liệu sẵn có (4) | `title_available`, `authors_available`, `years_available`, `arxiv_id_available` |
| Theo nhóm ứng viên (6) | `title_similarity_rank`, `author_similarity_rank`, `title_score_gap_to_best_other`, `author_score_gap_to_best_other`, `title_score_relative_mean`, `candidate_count` |

| Quyết định với 12 cột ngoài E6 | Cột | Lý do |
| --- | --- | --- |
| Thử loại khỏi mô hình mặc định | `title_token_jaccard`, `author_surname_jaccard`, `author_count_ratio`, `year_within_one`, `year_abs_diff_arxiv` | Tương quan Spearman giữa Jaccard tiêu đề và containment là 0,9803. Cột đếm tỷ lệ tác giả có ROC-AUC 0,5929 trên train thủ công. Cột năm lệch theo ID có tương quan 0,9967 với độ lệch năm chuẩn. E1 giữ cả năm cột để so sánh. |
| Tạm loại nhóm viết tắt | `author_initials_overlap`, `first_author_initials_match`, `author_initials_jaccard` | AUC thủ công lần lượt 0,6801, 0,6638 và 0,6808. `first_author_initials_mismatches.csv` giữ tên gốc ở hai phía cho các cặp dương thủ công có họ đầu khớp nhưng điểm initials bằng 0. Có 69 cặp thỏa điều kiện này trong mẫu. |
| Giữ để chẩn đoán | `bib_arxiv_id_ambiguous`, `ref_year_conflict`, `bib_year_from_doi`, `ref_year_from_arxiv` | Giải thích xung đột định danh, khác biệt năm và nguồn năm suy ra. Các cột này vẫn có trong E1. |

## 2. Bảy feature mới

TF-IDF dùng tiêu đề đã chuẩn hóa của cả hai phía. Mỗi tiêu đề khác nhau đóng góp một văn bản, chỉ từ paper thuộc `train`. Từ vựng và IDF đã fit được dùng lại khi tính `valid` và `test`. Các feature theo nhóm dùng toàn bộ ứng viên cùng `(arxiv_id, citation_key)`. Pipeline giữ trọn nhóm qua ranh giới batch, tính feature trước khi ghép nhãn và trước mọi bước lấy mẫu. [TF-IDF](feature_engineering/tfidf_features.py) · [Nhóm ứng viên](feature_engineering/relative_features.py)

| Feature | Tính và xử lý giá trị thiếu |
| --- | --- |
| `title_tfidf_cosine` | Cosine giữa hai vector TF-IDF từ unigram. Giá trị từ 0 đến 1. Một phía rỗng hoặc không có từ trong từ vựng train cho `null`. Hai vector hợp lệ không có từ chung cho 0. |
| `title_similarity_rank` | Xếp hạng giảm dần theo `title_char_trigram_dice`. Rank bắt đầu từ 1, điểm bằng nhau cùng rank nhỏ nhất, ví dụ 1, 1, 3. Thiếu điểm cho `null`. |
| `author_similarity_rank` | Cùng quy tắc rank, dùng `author_surname_containment`. |
| `title_score_gap_to_best_other` | Điểm trigram của ứng viên trừ điểm cao nhất trong các ứng viên còn lại. Đồng hạng đầu cho gap 0. Thiếu điểm của ứng viên hoặc thiếu đối thủ có điểm cho `null`. |
| `author_score_gap_to_best_other` | Cùng quy tắc gap, dùng điểm containment của họ. |
| `title_score_relative_mean` | Điểm trigram trừ trung bình các điểm trigram có giá trị trong nhóm. Nếu chỉ mình ứng viên có điểm, kết quả là 0. Thiếu điểm của ứng viên cho `null`. |
| `candidate_count` | Tổng số ứng viên, kể cả ứng viên thiếu điểm. Mọi dòng của một mục có cùng giá trị. Mục không có ứng viên được biểu diễn bằng giá trị 0 ở `entry_index.parquet`. |

Ví dụ, hai mục cùng có ứng viên đầu đạt 0,95. Nếu ứng viên thứ hai lần lượt đạt 0,35 và 0,94, gap của ứng viên đầu là 0,60 và 0,01. Cột gap thể hiện sự khác biệt khi hai điểm tuyệt đối bằng nhau.

## 3. ROC-AUC và coverage

`analysis/feature_statistics.csv` ghi ROC-AUC trên các cặp có điểm, coverage toàn nhóm, coverage của từng lớp, số cặp đúng và sai có điểm, trung bình theo lớp và `coverage_adjusted_auc`. Công thức tổng hợp là **0,5 + coverage × (AUC − 0,5)**. Đây là chỉ số mô tả, đưa điểm về gần 0,5 khi độ phủ thấp. Rank và chênh lệch năm tuyệt đối dùng hướng giá trị càng thấp càng tốt. Nếu chỉ có một lớp khả dụng hoặc feature thiếu chiều ưu tiên, AUC để trống. Hai biểu đồ `auc_coverage_manual.png` và `auc_coverage_automatic.png` đặt cả hai đại lượng trên cùng đồ thị.

Mẫu chạy V2 gồm **109 paper, 122.379 cặp và 4.821 mục BibTeX**. Tập train dùng 13 paper thủ công và 80 paper tự động chọn với seed 42, gồm **105.052 cặp**. Có 5.620 cặp train thủ công và 86.820 cặp train tự động có nhãn. TF-IDF fit trên **3.577 tiêu đề train khác nhau**. Mẫu giữ toàn bộ paper trong hai split đánh giá. Số liệu dùng snapshot Parquet đầu vào M3 hiện có.

| Feature mới | AUC thủ công | Coverage thủ công | AUC điều chỉnh thủ công | AUC tự động | Coverage tự động |
| --- | ---: | ---: | ---: | ---: | ---: |
| `title_tfidf_cosine` | 0,9915 | 64,84% | 0,8187 | 0,9999 | 78,65% |
| `title_similarity_rank` | 0,9843 | 64,57% | 0,8127 | 0,9834 | 78,55% |
| `author_similarity_rank` | 0,8721 | 94,82% | 0,8529 | 0,8546 | 94,63% |
| `title_score_gap_to_best_other` | 0,9984 | 64,57% | 0,8219 | 0,9998 | 78,48% |
| `author_score_gap_to_best_other` | 0,9567 | 94,82% | 0,9330 | 0,9572 | 94,56% |
| `title_score_relative_mean` | 0,9963 | 64,57% | 0,8205 | 0,9984 | 78,55% |
| `candidate_count` | — | 100,00% | — | — | 100,00% |

Gap theo tiêu đề đạt AUC thủ công cao nhất trong các cột mới. Gap theo tác giả có AUC thủ công thấp hơn nhưng độ phủ cao hơn khoảng 30 điểm phần trăm. Cặp chỉ số cho thấy vì sao hai cột có thể hữu ích trong các nhóm mục BibTeX khác nhau. Các số này được đo ở cấp cặp trên train.

## 4. Ablation E1–E6 trên validation

Mọi thí nghiệm dùng cùng ứng viên, nhãn, seed 42 và HistGradientBoosting với 30 vòng. Bảng dùng 80 mục thủ công và 190 mục tự động có nhãn ở validation. E2 giữ 15 cột từ E3 bằng cách bỏ `title_length_ratio`, `doi_match_ref_arxiv`, `year_signed_diff` và `key_title_hint_match`. Thành phần E2 là cấu hình đối chứng cho thí nghiệm này.

| Thí nghiệm | Số cột | MRR@5 chung | MRR@5 thủ công | MRR@5 tự động |
| --- | ---: | ---: | ---: | ---: |
| E1 — Original | 31 | 0,4556 | 0,4000 | 0,4789 |
| E2 — Core | 15 | 0,4593 | 0,4125 | 0,4789 |
| E3 — Reduced | 19 | 0,4593 | 0,4125 | 0,4789 |
| E4 — Reduced + TF-IDF | 20 | 0,4593 | 0,4125 | 0,4789 |
| E5 — Reduced + Relative | 25 | 0,4593 | 0,4125 | 0,4789 |
| E6 — Enhanced | 26 | 0,4593 | 0,4125 | 0,4789 |

E3 tăng **0,0037** MRR@5 chung so với E1 trên mẫu. E4, E5 và E6 bằng E3. Với quy ước mục `no_match` có RR bằng 0, MRR@5 chung tối đa của validation hiện tại là **124/270 = 0,4593**. E3–E6 đều chạm mức này, nên mẫu hiện tại không phân biệt được lợi ích bổ sung của TF-IDF và feature theo nhóm. Nhãn tự động có thể phản ánh các quy tắc tạo nhãn dựa trên tiêu đề, họ tác giả, năm hoặc arXiv ID. Cần ưu tiên đọc cột thủ công khi đánh giá khả năng khái quát. Số liệu ablation trên đây chỉ áp dụng cho mẫu 109 paper, chưa có MRR@5 của lượt huấn luyện toàn bộ train.

## 5. Tái lập

Chạy từ thư mục gốc của repo bằng PowerShell.

```powershell
python -m pip install -r .\src\milestone3_feature_engineering\requirements.txt
python -X utf8 .\src\milestone3_feature_engineering\main.py
python -X utf8 -m unittest src.milestone3_feature_engineering.feature_engineering.test_pipeline -v
```

Chọn thư mục V2 có file `COMPLETE`, rồi dùng cùng split cho mọi thí nghiệm.

```powershell
$run = ".\src\milestone3_feature_engineering\output\run_..."
$splits = ".\src\milestone3_feature_engineering\input\publication_splits.parquet"
$hgbParams = if ($PSVersionTable.PSVersion -lt [version]'7.3' -or $PSNativeCommandArgumentPassing -eq 'Legacy') {
    '{\"max_iter\":30}'
} else {
    '{"max_iter":30}'
}
foreach ($experiment in @("E1", "E2", "E3", "E4", "E5", "E6")) {
    $model = ".\models\m3-v2\$experiment.joblib"
    python -m src.matching_model.train --features $run --splits $splits --feature-set $experiment --model hgb --params $hgbParams --seed 42 --out $model
    if ($LASTEXITCODE -ne 0) { throw "Training failed for $experiment" }
    python -m src.matching_model.evaluate --features $run --splits $splits --model-file $model --partition valid --out-dir ".\results\m3-v2\$experiment"
    if ($LASTEXITCODE -ne 0) { throw "Evaluation failed for $experiment" }
}
```
