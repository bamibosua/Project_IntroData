# Milestone 3 — Feature Engineering

Mỗi dòng trong `train_features.parquet`, `valid_features.parquet` và `test_features.parquet` mô tả một cặp gồm một mục BibTeX và một reference ứng viên của cùng paper đang trích dẫn. Các đặc trưng được tính trong [build_features.py](feature_engineering/build_features.py).

## Chạy nhanh bằng PowerShell

### 1. Chuẩn bị đầu vào

Đặt 5 file sau trong `src/milestone3_feature_engineering/input/`.

| File | Dùng để làm gì |
| --- | --- |
| `bibtex_clean.parquet` | Các mục BibTeX đã làm sạch. |
| `references_clean.parquet` | Metadata reference ứng viên của từng paper. |
| `manual_labels.parquet` | Nhãn gán thủ công. |
| `auto_labels.parquet` | Nhãn gán tự động. |
| `publication_splits.parquet` | Danh sách paper theo `train`, `valid` và `test`. |

### 2. Chạy pipeline

Mở PowerShell tại thư mục gốc `Project_IntroData`. Cài thư viện lần đầu, rồi chạy [main.py](main.py).

```powershell
python -m pip install -r .\src\milestone3_feature_engineering\requirements.txt
python -X utf8 .\src\milestone3_feature_engineering\main.py
```

Dùng `--input` hoặc `--output` nếu dữ liệu nằm ở thư mục khác.

```powershell
python -X utf8 .\src\milestone3_feature_engineering\main.py --input .\m3_input --output .\m3_output
```

### 3. Kiểm tra kết quả

Pipeline in `[DONE]` và tạo file `COMPLETE` khi chạy xong. Mặc định, kết quả nằm trong `src/milestone3_feature_engineering/output/run_*/`.

- `candidate_pairs_clean.parquet` chứa các cặp ứng viên. `entry_index.parquet` ghi danh sách mục BibTeX và số ứng viên của từng mục.
- Ba bảng feature và nhãn để chạy model nằm ở `features/train_features.parquet`, `features/valid_features.parquet` và `features/test_features.parquet`.
- `feature.parquet` là bản xem nhanh của lô feature vừa tính xong (gồm cả thông tin split và nhãn, luôn giữ trọn nhóm ứng viên của từng mục). Mở lại file để thấy lô mới. Khi bước tính feature kết thúc, file gộp chứa tất cả cặp đã xử lý.
- Model mặc định dùng 26 cột E6 từ schema Parquet. File giữ thêm các cột dùng cho E1–E5. `pipeline_statistics.json` và `analysis/` chứa thống kê.

Xem thêm [hướng dẫn bàn giao cho người thứ 4](feature_engineering/README_FEATURE_ENGINEERING.md#handover-to-person-4).

Bộ cột mặc định và kết quả đo mới nằm trong [evaluate.md](evaluate.md). Các bảng dưới đây mô tả 31 feature gốc của E1.

## 1. Tiêu đề

Pipeline giữ ký tự Hy Lạp trong tiêu đề khoa học. Ví dụ, `\alpha` và `α` có thể khớp, còn `α` và `β` vẫn được phân biệt.

Các phép so sánh dùng tiêu đề đã chuẩn hóa. Mỗi dòng dưới đây ghi rõ cách tính, giá trị trả về và trường hợp nên dựa thêm vào feature khác.

| Feature | Đo gì? | Giá trị trả về | Cách dùng và giới hạn |
| --- | --- | --- | --- |
| `title_exact` | So khớp toàn bộ chuỗi sau chuẩn hóa. | `1` nếu giống hệt, `0` nếu khác, `null` nếu thiếu một tiêu đề. | **Cốt lõi.** Dễ giải thích và mạnh khi dữ liệu sạch. Sai khác nhỏ trong cách viết cũng làm điểm về `0`. |
| `title_token_jaccard` | Số từ chung chia cho số từ khác nhau xuất hiện trong cả hai tiêu đề. | Từ `0` đến `1`. Điểm `1` khi hai tập từ giống nhau. `null` nếu thiếu một tập từ. | **Cốt lõi.** So được tiêu đề có thứ tự từ khác nhau. Mỗi từ chỉ được tính một lần và có trọng số như nhau. |
| `title_token_containment` | Số từ chung chia cho số từ trong tập nhỏ hơn. | Từ `0` đến `1`. Điểm `1` khi toàn bộ tập từ nhỏ hơn xuất hiện ở phía kia. `null` nếu thiếu một tập từ. | **Cốt lõi.** Hữu ích với tiêu đề bị rút gọn. Một tiêu đề ngắn và chung chung vẫn có thể đạt `1`, nên xem cùng Jaccard và tỷ lệ độ dài. |
| `title_char_trigram_dice` | Hệ số Sørensen–Dice trên các cụm 3 ký tự liên tiếp. Lấy hai lần số cụm chung chia cho tổng số cụm của hai tập. | Từ `0` đến `1`. `null` nếu một tiêu đề có dưới 3 ký tự. | **Cốt lõi.** Giữ được tín hiệu khi có lỗi chính tả nhỏ. Hai tiêu đề cùng chủ đề vẫn có thể chia sẻ nhiều cụm ký tự. |
| `title_length_ratio` | Độ dài tiêu đề ngắn chia cho độ dài tiêu đề dài. | Lớn hơn `0` và tối đa `1`. `null` nếu thiếu một tiêu đề. | **Bổ trợ.** Cho biết hai tiêu đề có chênh lệch nhiều về độ dài. Hai tiêu đề khác nội dung vẫn có thể dài bằng nhau. |
| `title_word_bigram_jaccard` | Số cặp từ liền nhau chung chia cho số cặp khác nhau. | Từ 0 đến 1, hoặc null nếu một tiêu đề có dưới hai từ. | Xét thêm thứ tự từ. Việc rút gọn tiêu đề có thể làm giảm điểm. |

**Ví dụ tiêu đề bị rút gọn.** `Deep Learning` và `Deep Learning for Image Recognition` có Jaccard bằng `2/5 = 0,4` và containment bằng `2/2 = 1`. Điểm containment cao phản ánh cả hai từ trong tiêu đề ngắn đều xuất hiện ở tiêu đề dài.

**Ví dụ lỗi chính tả.** `Learning` có 6 trigram và `Learnig` có 5 trigram. Hai tập có 4 cụm chung là `lea`, `ear`, `arn` và `rni`, nên Dice bằng `2 × 4 / (6 + 5) ≈ 0,727`.

## 2. Tác giả

| Feature | Đo gì? | Giá trị trả về | Cách dùng và giới hạn |
| --- | --- | --- | --- |
| `author_surname_jaccard` | Số họ chung chia cho số họ khác nhau trong hai danh sách. | Từ `0` đến `1`. `null` nếu thiếu tập họ ở một phía. | Cho điểm cao khi hai danh sách có nhiều họ chung. Danh sách bị rút gọn thường nhận điểm thấp hơn. |
| `author_surname_containment` | Số họ chung chia cho số họ trong tập nhỏ hơn. | Từ `0` đến `1`. `null` nếu thiếu tập họ ở một phía. | Hữu ích khi BibTeX chỉ ghi một phần số tác giả. Cần thêm tín hiệu khi danh sách ngắn chỉ có một họ phổ biến. |
| `first_author_match` | So họ đầu tiên tách được ở hai phía. | `1` nếu trùng họ, `0` nếu khác, `null` nếu thiếu họ để so. | Cho tín hiệu nhanh khi vị trí tác giả đầu được giữ nguyên. Họ trùng vẫn có thể thuộc hai người khác nhau. |
| `author_initials_overlap` | Số họ có ít nhất một cặp tên hoặc chữ cái đầu tương thích, chia cho số họ ở phía có ít họ phân tích được hơn. | Từ `0` đến `1`. `null` nếu một phía thiếu tên phân tích được. | Dùng được khi một phía viết tắt tên. Các tác giả cùng họ và cùng chữ cái đầu có thể nhận điểm tương thích. |
| `first_author_initials_match` | So họ và tên hoặc chữ cái đầu của tác giả đầu tiên ở hai phía. | `1` nếu tương thích, `0` nếu khác, `null` nếu thiếu thông tin để so. | Phân biệt tốt hơn trường hợp chỉ trùng họ. Chất lượng phụ thuộc vào việc tách đúng họ và tên. |
| `author_surname_order_overlap` | Tỷ lệ họ trùng ở cùng vị trí, tính trên độ dài danh sách ngắn hơn sau khi bỏ các cụm như `et al.`. | Từ `0` đến `1`. `null` nếu một phía còn dưới hai họ. | Tận dụng thông tin thứ tự tác giả. Đổi thứ tự hoặc thiếu tên ở giữa danh sách có thể làm giảm điểm. |
| `author_count_ratio` | Số tác giả có họ tách được của phía ít hơn chia cho phía nhiều hơn. | Lớn hơn 0 và tối đa 1, hoặc null nếu thiếu tác giả. | Tín hiệu phụ khi danh sách tác giả bị rút ngắn. |
| `author_initials_jaccard` | Số họ có tên hoặc chữ cái đầu tương thích chia cho tổng số họ hai bên sau khi trừ số họ tương thích. | Từ 0 đến 1, hoặc null nếu thiếu tên để so. | Cho điểm thấp hơn khi hai danh sách còn nhiều họ khác nhau. |

## 3. arXiv ID, DOI và năm

| Feature | Đo gì? | Giá trị trả về | Cách dùng và giới hạn |
| --- | --- | --- | --- |
| `arxiv_id_match` | So ID duy nhất tìm được từ metadata BibTeX với ID ứng viên sau chuẩn hóa. | `1` nếu trùng, `0` nếu hai ID hợp lệ khác nhau, `null` nếu thiếu ID hợp lệ ở một phía. | Tín hiệu mạnh khi ID nguồn đáng tin. Mục BibTeX có nhiều ID mâu thuẫn sẽ thiếu giá trị so sánh này. |
| `doi_match_ref_arxiv` | Lấy ID từ `bib_doi` dạng `10.48550/arXiv.…` và so với `ref_arxiv_id`. | `1` nếu trùng, `0` nếu hai ID hợp lệ khác nhau, `null` nếu thiếu ID để so. | Dùng được khi bảng reference chỉ có arXiv ID. Phép so sánh dựa riêng vào ID đọc từ DOI. |
| `bib_arxiv_id_ambiguous` | Kiểm tra có nhiều arXiv ID khác nhau trong metadata BibTeX. | 1 nếu có nhiều ID, 0 ở các trường hợp còn lại. | Cờ rà xung đột. Khi có xung đột, arxiv_id_match nhận null. |
| `year_abs_diff` | Hiệu tuyệt đối giữa năm của mục BibTeX và năm của reference ứng viên. | Số nguyên từ `0` trở lên. `null` nếu thiếu năm ở một phía. | Năm gần nhau hỗ trợ matching. Bản preprint và bản xuất bản có thể khác năm. |
| `year_signed_diff` | Năm BibTeX trừ năm ứng viên. | Số nguyên có dấu hoặc null nếu thiếu năm. | Cho biết hướng chênh lệch. |
| `year_within_one` | Kiểm tra chênh lệch tuyệt đối có tối đa một năm. | 1 nếu có, 0 nếu chênh hơn một năm, null nếu thiếu năm. | Tóm tắt độ chênh thường gặp giữa preprint và bản xuất bản. |
| `year_abs_diff_arxiv` | So năm BibTeX với năm suy từ ID ứng viên. | Chênh lệch tuyệt đối hoặc null nếu thiếu năm. | Tận dụng năm từ ID, kể cả khi ngày nộp có giá trị. |
| `ref_year_conflict` | So năm trong ngày nộp với năm đọc từ ID ứng viên. | 1 nếu khác, 0 nếu giống, null nếu thiếu một nguồn. | Cờ để rà độ nhất quán của năm. |
| `bib_year_from_doi` | Cho biết năm BibTeX được bổ sung từ arXiv DOI. | `1` khi năm gốc thiếu và dùng năm suy từ DOI. `0` ở các trường hợp còn lại. | Giúp model nhận biết nguồn của năm đang dùng để so sánh. |
| `ref_year_from_arxiv` | Cho biết năm của ứng viên được lấy từ arXiv ID. | `1` nếu dùng năm từ ID. `0` nếu dùng ngày nộp hoặc chưa xác định được năm. | Dùng cùng `years_available` để phân biệt năm có sẵn với trường hợp thiếu năm. |

## 4. Gợi ý từ citation key

Chỉ lấy gợi ý từ key có cấu trúc như `smith2020deep`.

| Feature | Đo gì? | Giá trị trả về | Cách dùng và giới hạn |
| --- | --- | --- | --- |
| `key_author_match` | So họ tìm trong key với họ tác giả đầu tiên của ứng viên. | 1 nếu trùng, 0 nếu khác, null nếu thiếu dữ liệu. | Tín hiệu phụ vì cấu trúc key tùy tác giả. |
| `key_title_hint_match` | Tìm từ hoặc cụm từ lấy từ key trong tiêu đề ứng viên. | 1 nếu tìm thấy, 0 nếu không có, null nếu thiếu dữ liệu. | So đúng từ hoặc cụm từ sau chuẩn hóa. |
| `key_year_abs_diff` | So năm trong key với năm của ứng viên. | Chênh lệch tuyệt đối hoặc null nếu thiếu năm. | Năm trong key là gợi ý để matching. |

## 5. Cờ dữ liệu có sẵn

| Feature | Giá trị trả về |
| --- | --- |
| `title_available` | `1` nếu cả hai tiêu đề dùng được sau chuẩn hóa, `0` nếu thiếu một phía. |
| `authors_available` | `1` nếu tách được ít nhất một họ ở mỗi phía, `0` nếu thiếu họ ở một phía. |
| `years_available` | `1` nếu có năm dùng để so ở cả hai phía, `0` nếu thiếu một phía. |
| `arxiv_id_available` | `1` nếu đủ hai ID hợp lệ để tính `arxiv_id_match`, `0` nếu thiếu ID để so. |

## 6. Khóa và metadata

| Trường | Giá trị trả về | Mục đích |
| --- | --- | --- |
| `arxiv_id` | Chuỗi ID của paper đang trích dẫn. | Xác định paper chứa mục BibTeX. |
| `citation_key` | Chuỗi khóa của mục BibTeX. | Ghép với `arxiv_id` để xác định mục BibTeX. |
| `ref_arxiv_id` | Chuỗi arXiv ID của ứng viên. | Ghép với hai trường trên để xác định một cặp ứng viên. |
| `bib_cited_arxiv_id` | Chuỗi ID nếu xác định được đúng một ID trong BibTeX, hoặc `null`. | Đối chiếu ID trích từ DOI, URL hoặc trường BibTeX khác. |
| `bib_doi_arxiv_year` | Năm preprint suy từ arXiv DOI, hoặc `null`. | Kiểm tra nguồn của năm suy ra khi rà dữ liệu. |

## 7. Kiểm tra đầu ra trên dữ liệu thật

Mẫu gồm **232.983 cặp ứng viên từ 221 paper** lấy từ hai bảng sạch. Các tỷ lệ dưới đây tính trên toàn bộ cặp trong mẫu.

| Feature | `null` | Bằng `0` | Lớn hơn `0` |
| --- | ---: | ---: | ---: |
| `title_char_trigram_dice` | 23,02% | 4,27% | 72,71% |
| `title_length_ratio` | 23,01% | 0% | 76,99% |
| `author_surname_order_overlap` | 38,77% | 57,95% | 3,28% |

Trên tập `test` gán nhãn thủ công, điểm trung bình ở các dòng có giá trị lần lượt là `0,663` so với `0,145` cho trigram, `0,902` so với `0,685` cho tỷ lệ độ dài, và `0,596` so với `0,029` cho thứ tự họ tác giả. Mỗi cặp số so sánh cặp đúng với ứng viên sai của cùng mục BibTeX. Phép kiểm tra này dùng để rà độ phủ và khả năng phân biệt của từng feature.

**Kết quả sau khi tích hợp.** Pipeline chạy thử 280.022 cặp từ 209 paper thật. Trên các cặp có giá trị trong `train` gán nhãn thủ công, điểm trung bình của cặp đúng và các ứng viên sai cùng mục BibTeX lần lượt là 0,884 và 0,022 cho word bigram, 0,213 và 0,008 cho Jaccard theo chữ cái đầu, 0,869 và 0,024 cho khớp họ trong key.

`bib_arxiv_id_ambiguous` bằng 0 trên mẫu thử. Kiểm tra toàn bộ 643.079 mục BibTeX trong các split cho thấy 16 mục có ID mâu thuẫn, tương ứng 473 cặp. Báo cáo `analysis/feature_statistics.csv` ghi số giá trị `null` và bằng 0 theo nguồn nhãn.

Xem lệnh chạy và định dạng file bàn giao trong [README của pipeline](feature_engineering/README_FEATURE_ENGINEERING.md).

Dùng các điểm tiêu đề, họ tác giả và ID làm bộ feature chính để thử model. Các biến chênh lệch năm, độ dài và citation key bổ sung tín hiệu khi thiếu metadata. Nên so sánh theo nhóm feature trên `valid`, ưu tiên xem riêng nhãn thủ công vì nhãn tự động có thể dùng những quy tắc giống feature.
