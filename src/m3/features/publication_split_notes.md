# Nguồn gốc 15.964 paper dùng trong Milestone 3

## Tập paper được chia vào train, validation và test

Trong 20.000 paper của dự án, **15.964 paper** được đưa vào các tập `train`, `valid` và `test` của Milestone 3. Con số này là tổng của hai nhóm paper có bản ghi trong bộ nhãn của Người 2.

| Nguồn nhãn | Số paper duy nhất |
| --- | ---: |
| `manual_labels.parquet` | 21 |
| `auto_labels.parquet` | 15.943 |
| **Tổng** | **15.964** |

Hai nhóm không trùng `arxiv_id`. Script `data_split.py` lấy ID từ hai bộ nhãn, chia tập ở cấp paper và ghi một dòng cho mỗi paper vào `publication_splits.parquet`. Bước tạo ứng viên đọc danh sách này để chọn các paper cần xử lý. Mỗi paper giữ toàn bộ cặp giữa mục BibTeX và reference ứng viên của chính paper đó. [Code chia tập](../m3_labeling/data_split.py#L130) · [File split](input/publication_splits.parquet)

## Đối chiếu với 20.000 paper

Đối chiếu `arxiv_id` trong `papers_clean.parquet` với `bibtex_clean.parquet`, `references_clean.parquet` và `publication_splits.parquet` cho thấy có **4.036 paper ngoài split**.

| Tình trạng dữ liệu của paper ngoài split | Số paper |
| --- | ---: |
| Có mục BibTeX sạch, thiếu reference ứng viên | 2.728 |
| Có reference ứng viên, thiếu mục BibTeX sạch | 817 |
| Thiếu dữ liệu ở cả hai bảng | 371 |
| Có dữ liệu ở cả hai bảng và vắng trong cả hai file nhãn | 120 |
| **Tổng** | **4.036** |

Tổng cộng có **16.084 paper** xuất hiện ở cả hai bảng sạch. Trong số đó, **15.964 paper** có bản ghi nhãn và được chia tập. Bước gán nhãn tự động còn kiểm tra cờ `labeling_candidate` và mặc định loại paper bị cách ly do xung đột reference. Đối chiếu các Parquet hiện có chỉ xác nhận 120 paper có dữ liệu ở cả hai bảng và vắng trong bộ nhãn. Cần báo cáo lọc tương ứng với lượt gán nhãn để xác định nguyên nhân của từng paper trong nhóm này. [Điều kiện gán nhãn tự động](../m3_labeling/auto_labeling.py#L493)
