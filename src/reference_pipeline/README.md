# Reference pipeline

Bản này được sửa từ các file `main(6).py`, `papers_bib_loader(1).py` và `reference_dedup_audit(2).py` mà nhóm cung cấp.

## Thay đổi

- **Không còn `--bbl-dir`, không còn fallback vào thư mục `Project_IntroData/bbl`.**
- Tìm `.bib` **và** `.bbl` bên trong `Project_IntroData/papers` theo đúng `arxiv_id` / `version` bằng `find_papers_bib_files` và hàm mới `find_papers_bbl_files`.
- Thứ tự *fallback* khi xử lý **một version**: `merged.tex` → `papers/*.bib` → `papers/*.bbl`. Nếu một bước trả về reference đã parse thành công, bước sau không được dùng. **Không tự hợp nhất đồng thời cả 3 nguồn trong cùng một version.**
- `.bbl` được trích xuất bằng `extract_bibitems()`, rồi gọi `parse_reference()` → `normalize_reference()` → `deduplicate_references()` → `export_bibtex()` giống logic hiện tại.
- Ghi trạng thái riêng cho `parsed_structure`, `papers_bib` và `papers_bbl` trong `reference_processing_summary.json`.
- In `[NO_REF VERSION]` cho từng version 0 reference và `[NO_REF PAPER]` khi **mọi version** của publication đều 0 reference. Tạo `reference_output/no_reference_paper_ids.json` là **JSON array** các tên folder paper, dùng được ngay với `export_papers_without_ref.py`.
- Audit `reference_dedup_audit.py` tìm `.bbl` trong **papers/** kể cả khi `.bib` hoặc `merged.tex` trích xuất thành công (để phát hiện `.bbl` lỗi), không còn `--bbl-dir`.
- Paper có ít nhất một reference được xuất vào `reference_output/papers_with_ref/<paper>/`.
- Với paper có 0 reference, `papers_without_ref/empty_merged_tex/` chứa các paper có TeX rỗng hoặc chỉ có comment ở mọi phiên bản đã duyệt. `papers_without_ref/manual_references/` chứa các paper có dấu hiệu danh mục tham khảo viết tay trong TeX.
- Paper chưa đủ dữ liệu để phân nhóm nằm trực tiếp dưới `papers_without_ref/`. Xem `no_ref_diagnosis` trong báo cáo để biết tình trạng từng phiên bản.
- Mỗi thư mục paper chứa `references.bib` và `cite_map.json`. File báo cáo nằm ở `reference_output/` hoặc thư mục audit độc lập.
- Khi `main.py` chạy xong, thư mục `--output` có thêm `bibtex.jsonl` với một dòng cho mỗi mục BibTeX của lượt chạy.

## Đường dẫn minh họa

```
Project_IntroData/
├── parsed_structure/parsed_structure/
│   └── 2511-11709/v1/merged.tex
├── papers/
│   └── 2511-11709/v1/
│       ├── main.bib
│       └── main.bbl
└── src/
    └── reference_pipeline/
        ├── main.py
        ├── reference_dedup_audit.py
        ├── extracted_jsonl.py
        ├── export_papers_without_ref.py
        ├── extraction/
        │   ├── papers_bib_loader.py
        │   ├── reference_extractor.py
        │   ├── manual_reference_extractor.py
        │   └── reference_diagnostics.py
        ├── processing/
        │   ├── reference_classify.py
        │   ├── reference_parser.py
        │   ├── reference_normalizer.py
        │   └── reference_deduplicator.py
        └── exporting/
            ├── reference_exporter.py
            └── reference_output_layout.py
```

- `extraction/` đọc nguồn TeX, BibTeX và BBL, đồng thời chẩn đoán paper có 0 reference.
- `processing/` nhận diện loại reference, phân tích metadata, chuẩn hóa và dedup.
- `exporting/` ghi BibTeX và JSONL, đồng thời quản lý đường dẫn kết quả theo nhóm.

## Chạy pipeline bằng PowerShell

Mở PowerShell tại thư mục chứa `Project_IntroData`. Trên máy hiện tại, dùng lệnh sau để vào đúng thư mục.

```powershell
Set-Location -LiteralPath "D:\University\Year 3\NMKHDL\project"
```

### Chạy toàn bộ

```powershell
python .\Project_IntroData\src\reference_pipeline\main.py --output ".\reference_output"
```

Lệnh dùng `Project_IntroData\parsed_structure\parsed_structure` làm nguồn TeX và `Project_IntroData\papers` để tìm `.bib`, `.bbl`. Nếu dữ liệu ở chỗ khác, truyền đường dẫn bằng `--root` và `--papers-dir`.

### Chạy thử 100 paper

Dùng thư mục kết quả riêng để giữ kết quả của những lần chạy toàn bộ.

```powershell
python .\Project_IntroData\src\reference_pipeline\main.py --output ".\reference_output_sample" --max-papers 100
```

### Kiểm tra kết quả

Khi chạy xong, terminal in khối `[REF SUMMARY]`. Trong thư mục `--output`, xem `reference_processing_summary.json` để tra số liệu và `bibtex.jsonl` để lấy toàn bộ reference của lượt chạy.

### Chạy audit

```powershell
python .\Project_IntroData\src\reference_pipeline\reference_dedup_audit.py --root ".\Project_IntroData\parsed_structure\parsed_structure" --papers-dir ".\Project_IntroData\papers" --output ".\reference_output" --report-dir ".\dedup_audit_reports" --skip-synthetic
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

## Các papers có manual reference

2511-14812	
2511-16707	
2608-10216	
2608-10560	
2608-12575	
2609-14698	
2609-15919	

## Phân loại các manual reference

Pipeline tìm các định dạng dưới đây trong `merged.tex` hoặc `merge.tex` của từng phiên bản.

| Định dạng | Dấu hiệu trong TeX | Cách trích xuất |
| --- | --- | --- |
| **Danh mục CSL** | `\begin{CSLReferences}` hoặc `\begin{cslreferences}`, với từng mục có `\hypertarget{ref-<key>}{}` | Tách mục theo mốc `ref-<key>`. Nếu có `\CSLRightInline{...}`, đọc tới dấu ngoặc đóng tương ứng để giữ nội dung có ngoặc lồng. Với dạng chứa văn bản trực tiếp, lấy phần từ mốc hiện tại tới mốc tiếp theo hoặc tới cuối danh mục. Key xuất ra bỏ tiền tố `ref-`. |
| **Lệnh `\bibentry` tùy biến** | `\bibentry{\hypertarget{bib:<key>}{}...}` | Đọc toàn bộ khối `\bibentry{...}` theo ngoặc cân bằng, dùng nội dung sau `\hypertarget` làm reference và giữ nguyên key `bib:<key>`. |
| **Danh mục viết dạng văn bản** | Mục `References` hoặc `Bibliography` chứa các đoạn tác giả–năm hoặc nhãn như `[1]` và `\noindent[A]` | Khoanh vùng danh mục đến heading tiếp theo hoặc cuối tài liệu. Tách mục bằng dòng trống, `\newline\newline`, `\par\medskip` hoặc dòng bắt đầu bằng `\noindent[...]`. Giữ nhãn nếu có. Với mục tác giả–năm không có nhãn, tạo key `manual_<hash>` từ nội dung sau khi chuẩn hóa khoảng trắng. |

### File xử lý và luồng chạy

- [manual_reference_extractor.py](extraction/manual_reference_extractor.py) chứa `extract_manual_references()`. Hàm thử CSL, `\bibentry` rồi đến danh mục dạng văn bản và dùng kết quả của định dạng đầu tiên bắt được.
- [reference_extractor.py](extraction/reference_extractor.py) chứa `extract_bibitems()`, gọi extractor mới trước bước dò danh mục bằng văn bản tự do.
- [reference_diagnostics.py](extraction/reference_diagnostics.py) chứa `iter_reference_sections()` để dùng cùng ranh giới danh mục khi trích xuất và khi chẩn đoán paper có 0 reference.

Extractor giữ nội dung gốc của mỗi mục để parser xử lý metadata. Sau đó [main.py](main.py) đưa các mục qua chuẩn hóa và dedup của pipeline rồi ghi `references.bib`, `cite_map.json` và `bibtex.jsonl`.

Nhánh này đã được kiểm tra trên 7 paper thực, thu được **146 mục trước dedup** và **119 mục sau dedup**.

## Các file .bib khai báo có ký tự lạ đứng trước

2601-20042: được khai báo như 1@article 2@inprocess
2608-11492: được khai báo như "@article" "@misc"
