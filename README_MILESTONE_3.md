# Milestone 3 — Reference Matching Pipeline

Nhóm 4 ghép các mục BibTeX đã chuẩn hóa ở Milestone 2 với reference có arXiv ID lấy từ Semantic Scholar ở Milestone 1. Mỗi mục BibTeX chỉ được so với reference của cùng bài báo. Mô hình xếp hạng tối đa 5 ứng viên cho mỗi mục và kết quả cuối được xuất ra bảng `predictions`.

Checklist dựa trên bảng phân công *Phan_cong_Milestone_3_arXiv_nhom_4.pdf* và đề bài *Project Milestone 3 — Reference Matching Pipeline*. Trạng thái cập nhật ngày **01/12/2026** theo code và kết quả kiểm tra được trong workspace. Mục `[x]` có code hoặc kết quả tương ứng với đúng phần việc được mô tả. Mục `[ ]` còn việc cần làm hoặc chưa có kết quả để xác nhận.

## 1. Người 1 — Làm sạch và tích hợp dữ liệu

- [x] Đọc `bibtex` từ M2 và `references` từ M1. Chuẩn hóa tiêu đề, tác giả, năm, DOI và arXiv ID. Xử lý dòng thiếu, trùng hoặc xung đột, rồi ghi báo cáo chất lượng.
- [x] Có code kiểm tra schema và khóa liên kết. Đã xác nhận có Parquet cục bộ cho 5 bảng `papers`, `references`, `bibtex`, `elements` và `hierarchy`.
- [ ] Rà lại các citation key vướng giữa kết quả M2 và dữ liệu sạch trước khi chốt đầu vào gán nhãn. Xem `cleaning_report.json` và `quarantine.jsonl` để theo dõi các phát hiện về chất lượng.
- [ ] Nhận `predictions` từ Người 4, ghép đủ 6 bảng và kiểm tra lại schema của bộ dữ liệu cuối.

Bản dữ liệu sạch hiện có gồm **20.000 papers**, **342.107 references**, **127.676 mục BibTeX**, **9.499.358 elements** và **12.046.434 cạnh hierarchy**. Code nằm trong [m3-data-cleaning-integration](src/m3-data-cleaning-integration). Báo cáo của lượt chạy nằm ở [cleaning_report.json](src/milestone3_feature_engineering/m3-cleaning/cleaning_report.json).

## 2. Người 2 — Gán nhãn và chia tập

- [x] Có định dạng nhãn, script gộp `labels.csv`, matcher tự động theo arXiv ID và độ giống tiêu đề, tác giả, năm, cùng script kiểm tra nhãn và chia tập theo bài báo.
- [ ] Chốt nhãn thủ công của cả 4 thành viên theo bảng ở mục 5. Bàn giao `manual_labels.parquet` sau khi đối chiếu khóa và xác nhận nhãn.
- [ ] Chạy và kiểm tra automatic matching. Gán nhãn **mọi mục BibTeX** trong mỗi bài được chọn, trên ít nhất **10% số bài ngoài tập thủ công** và tối thiểu **8 bài**. Bàn giao `auto_labels.parquet` và báo cáo chất lượng nhãn.
- [ ] Xuất `publication_splits.parquet`. Mỗi tập `valid` và `test` gồm **4 bài thủ công + 4 bài tự động**. Tập `train` gồm các bài đã gán nhãn còn lại. Mỗi bài thuộc đúng một tập.

Mỗi nhãn dùng khóa `(arxiv_id, citation_key)`. `matched` có đúng một `groundtruth_arxiv_id` trong danh sách reference của bài. `no_match` là trường hợp đã kiểm tra và xác nhận không có reference phù hợp. `unlabel` là mục chưa có nhãn. Script gộp đang đọc `labels.csv`, còn trạng thái xác nhận nằm trong `review_audit.jsonl`. Bản CSV dùng để gộp cần phản ánh quyết định đã được thành viên xác nhận. [Code gán nhãn và chia tập](src/m3_labeling)

## 3. Người 3 — Tạo ứng viên và xây dựng đặc trưng

- [x] Tạo cặp `(mục BibTeX, reference)` trong cùng bài báo bằng [candidate_generation.py](src/milestone3_feature_engineering/feature_engineering/candidate_generation.py). Đã có kết quả cục bộ với **21 bài**, **935 mục BibTeX** và **23.024 cặp ứng viên**.
- [ ] Chạy lại bước tạo cặp với nhãn và split đã chốt. Lượt chạy hiện tại có `partition=unassigned` và cả **23.024 cặp** chưa có nhãn.
- [ ] Tạo đặc trưng gồm độ giống tiêu đề và tác giả, chênh lệch năm, DOI trùng khi hai phía có DOI và độ tương đồng TF-IDF. Xác định cách biểu diễn trường thiếu.
- [ ] Bàn giao bảng đặc trưng `X` và nhãn `y` theo từng cặp. Mỗi mục `matched` có một cặp dương, mỗi mục `no_match` có toàn cặp âm và mục `unlabel` được bỏ khỏi dữ liệu huấn luyện. Phân tích vì sao chọn từng đặc trưng, vẽ biểu đồ và cùng Người 4 xem đặc trưng nào cải thiện MRR@5.

Lượt chạy hiện tại ghi `candidate_pairs.parquet`, `entry_index.parquet` và [candidate_statistics.json](src/milestone3_feature_engineering/output/candidate_statistics.json) trực tiếp trong `output/`. Khi nối với bước 2 và bước 4, cần thống nhất tên file `auto_labels.parquet` với `automatic_labels.parquet` mà script tạo cặp đang tìm, và tên cột `reference_arxiv_id` với `ref_arxiv_id` mà model đang đọc.

## 4. Người 4 — Huấn luyện và đánh giá

- [x] Có code huấn luyện, so sánh và tinh chỉnh mô hình, xếp hạng ứng viên, tính MRR@5, phân tích lỗi và xuất `predictions`. [Code mô hình](src/matching_model)
- [ ] Nhận bảng đặc trưng và split chính thức. Huấn luyện bằng `train`, chỉnh tham số và chọn một mô hình bằng `valid`.
- [ ] Xếp hạng tối đa 5 ứng viên cho mỗi mục BibTeX trên `test` và báo cáo MRR@5 kèm phân tích lỗi. Mỗi mục có đáp án đúng ở hạng `r` đóng góp `1/r`. Mục không có đáp án đúng trong top 5 đóng góp 0.
- [ ] Bàn giao mô hình cuối, báo cáo MRR@5 và bảng `predictions` có một dòng cho mỗi mục BibTeX thuộc bài trong `train`, `valid` hoặc `test`. Schema gồm `arxiv_id`, `partition`, `citation_key`, `groundtruth_arxiv_id`, `cand_1`, `cand_2`, `cand_3`, `cand_4`, `cand_5`.

## 5. Việc chung — Review nhãn thủ công

Mỗi thành viên cần ít nhất **5 bài và 100 mục đã gán nhãn**, mỗi bài có ít nhất **20 mục**. Tổng yêu cầu của nhóm là **20 bài và 400 mục** trở lên. Số dưới đây được đếm theo `review_audit.jsonl` của từng người.

| Thành viên | Bài có hồ sơ review | Mục có hồ sơ review | Mục khớp với BibTeX sạch | Mục đã xác nhận |
| --- | ---: | ---: | ---: | ---: |
| Trương Phan Minh Hằng | 5 | 100 | 100 | 0 |
| Nguyễn Trần Trọng Nhân | 5 | 100 | 97 | 0 |
| Nguyễn Vĩnh Nguyên | 5 | 100 | 100 | 0 |
| Huỳnh Thị Yến Vy | 6 | 120 | 120 | 0 |
| **Tổng** | **21** | **420** | **417** | **0** |

- [x] Đã chuẩn bị hồ sơ review cho cả bốn thành viên, với 20 mục mỗi bài.
- [ ] Đối chiếu ba citation key còn thiếu trong `bibtex_clean.parquet` của Trọng Nhân. Các bài `2608.09059`, `2608.09060`, `2608.09076` hiện mỗi bài khớp 19/20 mục.
- [ ] Thành viên xác nhận các mục sau khi review. Cả 420 dòng đang có `human_confirmed=false` trong [hồ sơ hiện tại](src/milestone3_feature_engineering/manual_labeling).

## 6. Bàn giao và nộp bài

- [ ] Người 1 bàn giao dữ liệu sạch → Người 2 bàn giao nhãn và split → Người 3 bàn giao bảng đặc trưng → Người 4 trả `predictions` cho Người 1 tích hợp.
- [ ] Đăng dataset công khai trên Hugging Face dưới dạng Parquet chia shard cho 6 bảng. Dataset card khai báo một config cho mỗi bảng.
- [ ] Cập nhật cùng repo GitHub công khai của nhóm với source, `requirements.txt` và hướng dẫn tái lập pipeline. Giữ dữ liệu sinh ra ngoài repo source.
- [ ] Hoàn thành poster `.pptx` một trang A2 dọc, trình bày cách gán nhãn, lý do chọn đặc trưng, mô hình và MRR@5. Nộp poster, link Hugging Face và link GitHub qua Moodle.

## Chạy các phần đã có

Chạy từ thư mục `Project_IntroData` bằng PowerShell. Cài các thư viện bằng `python -m pip install -r src/requirements.txt`.

| Bước | Lệnh hoặc hướng dẫn |
| --- | --- |
| Làm sạch và kiểm tra đầu ra | Xem [hướng dẫn cấu hình và chạy cleaning](src/m3-data-cleaning-integration/README.txt). |
| Gán nhãn và chia tập | `python src/m3_labeling/run_m3_labeling.py --help` để xem các tham số trỏ tới dữ liệu sạch, thư mục nhãn đã xác nhận và thư mục output. |
| Tạo ứng viên từ dữ liệu hiện tại | `python src/milestone3_feature_engineering/feature_engineering/candidate_generation.py` đọc Parquet trong `input/` và audit của bốn thành viên trong `manual_labeling/`. |
| Huấn luyện và đánh giá | `python -m src.matching_model.train --help` và `python -m src.matching_model.evaluate --help` để xem tham số đầu vào cho bảng đặc trưng và split. |
