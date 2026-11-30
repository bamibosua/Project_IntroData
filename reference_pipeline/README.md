# Reference pipeline — `.bbl` trong `papers/`

Bản này được sửa từ các file `main(6).py`, `papers_bib_loader(1).py` và `reference_dedup_audit(2).py` mà nhóm cung cấp.

## Thay đổi

- **Không còn `--bbl-dir`, không còn fallback vào thư mục `Project_IntroData/bbl`.**
- Tìm `.bib` **và** `.bbl` bên trong `Project_IntroData/papers` theo đúng `arxiv_id` / `version` bằng `find_papers_bib_files` và hàm mới `find_papers_bbl_files`.
- Thứ tự *fallback* khi xử lý **một version**: `merged.tex` → `papers/*.bib` → `papers/*.bbl`. Nếu một bước trả về reference đã parse thành công, bước sau không được dùng. **Không tự hợp nhất đồng thời cả 3 nguồn trong cùng một version.**
- `.bbl` được trích xuất bằng `extract_bibitems()`, rồi gọi `parse_reference()` → `normalize_reference()` → `deduplicate_references()` → `export_bibtex()` giống logic hiện tại.
- Ghi trạng thái riêng cho `parsed_structure`, `papers_bib` và `papers_bbl` trong `reference_processing_summary.json`.
- In `[NO_REF VERSION]` cho từng version 0 reference và `[NO_REF PAPER]` khi **mọi version** của publication đều 0 reference. Tạo `reference_output/no_reference_paper_ids.json` là **JSON array** các tên folder paper, dùng được ngay với `export_papers_without_ref.py`.
- Audit `reference_dedup_audit.py` tìm `.bbl` trong **papers/** kể cả khi `.bib` hoặc `merged.tex` trích xuất thành công (để phát hiện `.bbl` lỗi), không còn `--bbl-dir`.
- Mỗi `reference_output/<paper>/` vẫn chỉ chứa `references.bib` và `cite_map.json`. File báo cáo chỉ nằm ở `reference_output/` hoặc folder audit độc lập.

## Đường dẫn minh họa

```
Project_IntroData/
├── parsed_structure/parsed_structure/
│   └── 2511-11709/v1/merged.tex
├── papers/
│   └── 2511-11709/v1/
│       ├── main.bib
│       └── main.bbl
└── reference_pipeline/
    ├── main.py
    ├── papers_bib_loader.py
    └── ...
```

## PowerShell (tại thư mục `milestone1`)

Chạy trước 100 bài:

```powershell
python .\Project_IntroData\reference_pipeline\main.py --root ".\Project_IntroData\parsed_structure\parsed_structure" --papers-dir ".\Project_IntroData\papers" --output ".\reference_output" --max-papers 100
```

Chạy toàn bộ:

```powershell
python .\Project_IntroData\reference_pipeline\main.py --root ".\Project_IntroData\parsed_structure\parsed_structure" --papers-dir ".\Project_IntroData\papers" --output ".\reference_output"
```

Audit riêng (không ghi đè output):

```powershell
python .\Project_IntroData\reference_pipeline\reference_dedup_audit.py --root ".\Project_IntroData\parsed_structure\parsed_structure" --papers-dir ".\Project_IntroData\papers" --output ".\reference_output" --report-dir ".\dedup_audit_reports" --skip-synthetic
```

**Không dùng `--bbl-dir`** trong bất kỳ lệnh nào nữa. Nếu thư mục `papers` không được cung cấp hoặc thiếu, chương trình không thể kiểm tra hai nguồn bổ sung đó.

## Lỗi / cảnh báo

Ví dụ:

```text
[NO_REF VERSION] 2511.11721/v1 NO_REFERENCES_IN_ALL_SOURCES: parsed_structure=no_references, papers_bib=no_bib_files, papers_bbl=no_bbl_files
[NO_REF PAPER] 2511.11721: 0 references in all checked versions
[BBL ERROR] 2511.11722/v1 BBL_NO_REFERENCES: .../papers/2511-11722/v1/main.bbl: No reference entries could be extracted for BibTeX export.
```

`NO_REF` chỉ có nghĩa là **pipeline chưa trích xuất được**, không khẳng định paper không có reference thật. File `.bbl` có thể có cấu trúc tùy biến mà extractor chưa hiểu, và `.bib` có thể chứa cả entry không được trích dẫn.

## Kiểm thử

Đã chạy test dữ liệu mô phỏng cho các tình huống: `merged.tex` có ref, `.bib` có ref, `.bbl` có ref, `.bbl` lỗi, nhiều version cùng reference, `.bbl` chỉ thuộc v3, dạng `PAPERv2`, `.BBL`, không tìm thấy ref cả ba nguồn; kiểm tra thống kê, 2 file cho mỗi paper, và `no_reference_paper_ids.json`. Chưa chạy trên thư mục `papers` thật của nhóm vì không được tải lên.
