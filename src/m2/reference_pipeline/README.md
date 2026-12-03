# Reference pipeline

Bản này được sửa từ các file `main(6).py`, `papers_bib_loader(1).py` và `reference_dedup_audit(2).py` mà nhóm cung cấp.

## Thay đổi

- **Không còn `--bbl-dir`, không còn fallback vào thư mục `Project_IntroData/bbl`.**
- Tìm `.bib` **và** `.bbl` bên trong `Project_IntroData/papers` theo đúng `arxiv_id` / `version` bằng `find_papers_bib_files` và hàm mới `find_papers_bbl_files`.
- Thứ tự *fallback* khi xử lý **một version**: `merged.tex` → `papers/*.bib` → `papers/*.bbl`. Nếu một bước trả về reference đã parse thành công, bước sau không được dùng. **Không tự hợp nhất đồng thời cả 3 nguồn trong cùng một version.**
- `.bbl` được trích xuất bằng `extract_bibitems()`, rồi gọi `parse_reference()` → `normalize_reference()` → `deduplicate_references()` → `export_bibtex()` giống logic hiện tại.
- Ghi trạng thái riêng cho `parsed_structure`, `papers_bib` và `papers_bbl` trong `reference_processing_summary.json`.
- Terminal in tiến độ mỗi 50 paper. Dùng `--verbose` để xem từng paper. Danh sách bài có 0 reference nằm trong `reference_output_reports/no_reference_paper_ids.json`.
- Audit `reference_dedup_audit.py` tìm `.bbl` trong **papers/** kể cả khi `.bib` hoặc `merged.tex` trích xuất thành công (để phát hiện `.bbl` lỗi), không còn `--bbl-dir`.
- Paper có ít nhất một reference được xuất vào `reference_output/papers_with_ref/<paper>/`.
- Với paper có 0 reference, `papers_without_ref/empty_merged_tex/` chứa các paper có TeX rỗng hoặc chỉ có comment ở mọi phiên bản đã duyệt. `papers_without_ref/manual_references/` chứa các paper có dấu hiệu danh mục tham khảo viết tay trong TeX.
- Paper chưa đủ dữ liệu để phân nhóm nằm trực tiếp dưới `papers_without_ref/`. Xem `no_ref_diagnosis` trong báo cáo để biết tình trạng từng phiên bản.
- Mỗi thư mục paper chứa `references.bib` và `cite_map.json`. Báo cáo chi tiết nằm trong thư mục `reference_output_reports` bên cạnh `reference_output`.
- Khi chạy xong, thư mục `--output` có `papers_with_ref`, `papers_without_ref`, `bibtex.jsonl` và `reference_statistics.json`.

## Đường dẫn minh họa

```
Project_IntroData/
├── parsed_structure/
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

### Chạy toàn bộ Milestone 2

Từ thư mục `project`, chạy lệnh sau để đọc nguồn đã tải trong `Project_IntroData\papers`.

```powershell
python -X utf8 .\Project_IntroData\src\run_m2.py --papers-dir .\Project_IntroData\papers --reference-output .\reference_output --workers 2
```

Lệnh chạy parsing, cleanup, trích xuất và dedup reference, rồi dedup full text. Thư mục `reference_output` chứa hai nhóm paper, `bibtex.jsonl` và `reference_statistics.json`. Các kết quả parsing, cleanup và full-text dedup của M2 nằm trong `Project_IntroData\data\output`.

### Chạy toàn bộ

```powershell
python -X utf8 .\Project_IntroData\src\m2\reference_pipeline\main.py --output ".\reference_output"
```

Lệnh dùng `Project_IntroData\parsed_structure` làm nguồn TeX và `Project_IntroData\papers` để tìm `.bib`, `.bbl`. Nếu dữ liệu ở chỗ khác, truyền đường dẫn bằng `--root` và `--papers-dir`.

### Chạy thử 100 paper

Dùng thư mục kết quả riêng để giữ kết quả của những lần chạy toàn bộ.

```powershell
python -X utf8 .\Project_IntroData\src\m2\reference_pipeline\main.py --output ".\reference_output_sample" --max-papers 100
```

### Kiểm tra kết quả

Khi chạy xong, terminal in khối `[REF SUMMARY]`. Trong thư mục `--output`, xem `reference_statistics.json` để tra số liệu và `bibtex.jsonl` để lấy toàn bộ reference của lượt chạy. Báo cáo chi tiết nằm ở thư mục cùng cấp, có hậu tố `_reports`.

### Kiểm tra lỗi trích xuất

`reference_field_errors.json` là một mảng JSON chứa tất cả mục `[REF CHECK]`, kể cả khi dùng `--error-limit` để giới hạn số dòng trên terminal. `reference_field_errors.jsonl` chứa cùng nội dung theo từng dòng để lọc nhanh.

`reference_field_errors.jsonl` ghi từng mục cần xem theo `arxiv_id`, `version`, `citation_key` và file nguồn. Báo cáo ghi trường thiếu, dấu hiệu title lẫn vào author, năm lẫn vào trang và lỗi đọc nguồn. Danh sách này được ghi trước dedup nên có thể thấy cùng một key ở nhiều version.

Terminal in mỗi reference cần kiểm tra trên một dòng `[REF CHECK]`, gồm ID paper, version, citation key và tất cả trường thiếu. Lỗi nguồn và version không trích xuất được reference có dòng riêng. Mặc định terminal chỉ hiển thị tiến độ và số liệu tổng hợp. Dùng `--error-limit 30` để xem chi tiết của 30 paper có cảnh báo đầu tiên.

Lọc các mục cần xem của paper `2601.18166` trong PowerShell.

```powershell
Select-String -Path ".\reference_output_reports\reference_field_errors.jsonl" -SimpleMatch '"arxiv_id": "2601.18166"' | ForEach-Object { $_.Line }
```

### Chạy audit

```powershell
python .\Project_IntroData\src\m2\reference_pipeline\reference_dedup_audit.py --root ".\Project_IntroData\parsed_structure" --papers-dir ".\Project_IntroData\papers" --output ".\reference_output" --report-dir ".\dedup_audit_reports" --skip-synthetic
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

Đã chạy test dữ liệu mô phỏng cho các tình huống: `merged.tex` có ref, `.bib` có ref, `.bbl` có ref, `.bbl` lỗi, nhiều version cùng reference, `.bbl` chỉ thuộc v3, dạng `PAPERv2`, `.BBL`, không tìm thấy ref cả ba nguồn; kiểm tra thống kê, 2 file cho mỗi paper, và `no_reference_paper_ids.json`. Các thay đổi trong mục Challenges được đối chiếu với các file nguồn liệt kê bên dưới.

## Challenges – Khó khăn khi trích xuất tài liệu tham khảo

| Khó khăn | Ví dụ từ dữ liệu gốc | Cách xử lý |
| --- | --- | --- |
| File TeX chứa nhiều nội dung ngoài danh mục, kể cả nội dung có tên và năm. | [2601.18159](../../parsed_structure/2601-18159/v1/merged.tex) khai báo `\bibliography{reference}` và có các khối `IEEEbiography` sau phần nội dung. Tài liệu trích dẫn thực nằm trong [reference.bib](../../papers/2601-18159/v1/reference.bib). | Giới hạn danh sách viết tay trong vùng References/Bibliography hoặc môi trường danh mục rõ ràng. Bỏ các khối tiểu sử trước khi trích xuất. Khi TeX chỉ gọi file danh mục, pipeline tiếp tục theo thứ tự nguồn tới .bib. |
| Cùng một ký hiệu in nghiêng được dùng cho hai trường khác nhau. | [2609.15233](../../parsed_structure/2609-15233/v1/merged.tex) dùng `\textit` cho title của `BCLSZ` và `{\it ...}` cho `BBS`, `BCS`. [main.bbl của 2601.18198](../../papers/2601-18198/v1/main.bbl) dùng ngoặc kép cho title và `\emph` cho tên tạp chí. | Xét vị trí tương đối của nhóm in nghiêng, danh sách tác giả và cụm thông tin xuất bản. Đọc riêng DOI, tập, số, trang, năm và nhà xuất bản khi nguồn có cú pháp đủ rõ. |
| Danh mục viết tay có thể đặt title trước author và chia thành nhiều danh sách. | [Phụ lục EBES của 2609.14600](../../papers/2609-14600/v1/EBESBIB/ebesbib.tex) đặt title ở dòng đầu, danh sách tác giả và tạp chí ở dòng tiếp theo, rồi thêm link DOI. Paper này cũng có [book.bbl](../../papers/2609-14600/v1/book.bbl) chứa các mục `\bibitem`. | Đọc từng `\item` trong các danh sách thuộc vùng phụ lục. Dùng ranh giới dòng cùng cụm tạp chí–tập–trang–năm để tách các trường. File .bbl là nguồn dự phòng theo thứ tự xử lý của từng phiên bản. |
| `\bibitem` viết tay thường dùng dấu phẩy hoặc dấu chấm thay cho trường metadata. | [2511.11731](../../parsed_structure/2511-11731/v1/merged.tex#L877) có volume La Mã, mã bài, số tạp chí, tên tác giả đảo, bộ sách và mục chỉ có link arXiv. | Đọc cụm thông tin xuất bản từ cuối mục, sau đó tách tên tạp chí, title và tác giả. Giữ volume La Mã như nguồn và để trống năm xuất bản nếu nguồn chỉ cung cấp arXiv ID. |
| `\bibitem` theo kiểu tác giả–năm đặt năm trước tiêu đề. | [2511.13350](../../parsed_structure/2511-13350/v1/merged.tex#L236) có dạng `Tác giả (năm) Tiêu đề. Tạp chí tập(số):trang`, tác giả tổ chức như `{CEREMA}`, mục chỉ có title và mục sách hoặc báo cáo. | Xác nhận cụm tác giả và năm ở đầu mục, sau đó dùng đuôi `tập(số):trang` hoặc thông tin xuất bản có dấu hiệu rõ để cắt title. Giữ dấu phẩy trong tên tạp chí hoặc mã bài như `100,231`. Khi nguồn ngắt title bằng `[...]`, giữ nguyên đoạn đã ghi. |
| Một số bài báo trong danh mục chỉ ghi tác giả, tạp chí, tập, trang và năm. Sách có thể dùng tên in nghiêng và cụm nhà xuất bản, địa điểm, năm. | [2511.15001](../../parsed_structure/2511-15001/v1/merged.tex#L371) có `Am. J. Phys.` và sách `Lorentzian Wormholes` của M. Visser. Một số tên tác giả dùng macro dấu tiếng TeX tự khai báo. | Giữ nguyên tên tạp chí viết tắt và để trống `title` của mục thiếu tiêu đề. Đọc title, nhà xuất bản, địa điểm và năm khi nguồn ghi rõ. Chỉ thay macro không tham số có nội dung là một chữ mang dấu đã nhận diện. |
| Một file `.bbl` có thể dùng chung `\newblock` cho bài báo, phim, tài liệu tổ chức và trang web. | [2511.14972](../../papers/2511-14972/v1/2025-11-arxiv.bbl#L8) dùng `plainnat`. Có mục bắt đầu bằng title, có mục dùng `tác giả → title → thông tin xuất bản`, và có URL chứa `%20`. | Xác định vai trò từng khối trước khi lấy trường, bỏ lệnh dàn trang như `\penalty0` và giữ nguyên URL đã mã hóa trong `\url{…}`. Lưu năm BCE và ngày truy cập dưới dạng ghi chú khi nguồn cung cấp. |
| Một số bài dùng macro riêng để viết tạp chí và mã arXiv. Một `\bibitem` cũng có thể chứa nhiều tài liệu. | [2601.18244](../../parsed_structure/2601-18244/v1/merged.tex) khai báo mẫu như `\PRD{9}{3320}{74}` và `\hepph{9901312}`. [2601.18166](../../parsed_structure/2601-18166/v1/merged.tex) có mục chỉ ghi số tạp chí, trang và năm. [2601.18187](../../parsed_structure/2601-18187/v1/merged.tex) có mục ghi năm sau dải trang và sách có cụm thông tin xuất bản. | Đọc các mẫu macro có thứ tự tham số rõ ràng trực tiếp từ khai báo TeX. Lưu tài liệu đầu vào các trường và giữ thông tin về tài liệu đi kèm trong `note` của cùng citation key. Tách tên tạp chí, tiêu đề, số, trang và năm theo cụm thông tin xuất bản có trong nguồn. |
| Một `.bbl` có thể chứa nhiều dạng tên tác giả và kiểu xuất bản. | [2601.22753](../../papers/2601-22753/v1/main.bbl) có `Họ, T.`, sách, chương sách và bài báo. [2601.18649](../../papers/2601-18649/v1/report.bbl) có tên viết tắt bỏ dấu chấm, dải số tạp chí `(1-4)` và mục chỉ ghi tập và năm. | Đọc từng `\bibitem` theo vai trò của `\newblock`. Tách danh sách tác giả trước, rồi đọc riêng tập, số, trang, năm và tên ấn phẩm. Với mục có tiêu đề chương và tên sách chứa chương, xuất `@incollection`. |
| Vị trí năm và kiểu ngoặc kép có thể khác nhau trong `\bibitem` viết tay. | [2601.22750](../../parsed_structure/2601-22750/v1/merged.tex#L209) ghi `tạp chí, năm, tập, trang`. [2601.18661](../../parsed_structure/2601-18661/v1/merged.tex#L665) dùng hai backtick mở và dấu ngoặc kép thẳng hoặc cong để đóng tiêu đề. | Dùng dấu định dạng và thứ tự các cụm để phân biệt năm với tập, giữ ký hiệu toán trong tiêu đề và lấy tên hội nghị, năm và số trang từ phần sau dấu ngoặc kép đóng. |
| Một số `\bibitem` viết `tạp chí, năm, tập: trang` hoặc dùng dấu chấm phẩy giữa các trường. | [2609.14635](../../parsed_structure/2609-14635/v1/merged.tex#L648) có `495: Paper No. 124770`. Mục sách cùng danh mục ghi `second edition`, tên bộ sách, `vol. 138`, nhà xuất bản và năm. | Dùng nhóm in nghiêng và cụm xuất bản ngay sau đó để xác định ranh giới. Tách tác giả và tiêu đề ở phần trước tạp chí. Với sách, phân biệt nhóm tiêu đề in nghiêng với phần ấn bản, bộ sách và nhà xuất bản. |
| Danh mục tạo bằng `aasjournal` có thể bỏ tiêu đề của bài được trích dẫn và dùng macro cho tên tạp chí. | Trong [.bbl của 2609.17830](../../papers/2609-17830/v1/PPNe-bCSPNe.bbl#L8), tên tạp chí có thể viết trực tiếp như `Astronomy Letters` hoặc dùng `\pasa`. Mã bài có thể bắt đầu bằng chữ, ví dụ `e002`. | Tách tác giả, năm, tạp chí, tập, trang hoặc mã bài và DOI theo bố cục AASTeX. Tra macro theo [tài liệu AASTeX](https://journals.aas.org/aastex-v6-3-author-guide/) và để trống tiêu đề khi `.bbl` bỏ trường này. |
| Nguồn có thể thiếu trường hoặc ghi theo định dạng riêng. | Các entry của .bib khai báo từng trường bằng dấu ngoặc có thể lồng nhau. Trích dẫn viết tay đôi khi chỉ có tác giả và năm, hoặc không có dấu tách title. | Giữ các trường được khai báo trong .bib và .bbl cấu trúc. Để trống trường chưa xác định được và ghi file, phiên bản, citation key cùng đoạn nguồn trong `reference_field_errors.jsonl`. Các cảnh báo giúp ưu tiên đối chiếu nguồn khi viết báo cáo. |

Code khoanh vùng danh mục nằm ở [reference_extractor.py](extraction/reference_extractor.py). Code đọc định dạng [manual](extraction/manual_reference_extractor.py) và [BibTeX](extraction/papers_bib_loader.py) đưa dữ liệu vào [reference_parser.py](processing/reference_parser.py) để tách các trường. Lượt chạy tiếp theo sẽ có số liệu mới cho các trường hợp trên.

## Cách bắt manual reference

Pipeline tìm các định dạng dưới đây trong `merged.tex` hoặc `merge.tex` của từng phiên bản.

| Định dạng | Dấu hiệu trong TeX | Cách trích xuất |
| --- | --- | --- |
| **Danh mục CSL** | `\begin{CSLReferences}` hoặc `\begin{cslreferences}`, với từng mục có `\hypertarget{ref-<key>}{}` | Tách mục theo mốc `ref-<key>`. Nếu có `\CSLRightInline{...}`, đọc tới dấu ngoặc đóng tương ứng để giữ nội dung có ngoặc lồng. Với dạng chứa văn bản trực tiếp, lấy phần từ mốc hiện tại tới mốc tiếp theo hoặc tới cuối danh mục. Key xuất ra bỏ tiền tố `ref-`. |
| **Lệnh `\bibitem{}` với key rỗng** | `\begin{thebibliography}{...}` chứa mục `\bibitem{}` hoặc `\bibitem[...]{ }` | Tách theo từng `\bibitem`, giữ key của các mục có key và sinh `manual_<hash>` cho các mục để trống. |
| **Lệnh `\bibentry` tùy biến** | `\bibentry{\hypertarget{bib:<key>}{}...}` | Đọc toàn bộ khối `\bibentry{...}` theo ngoặc cân bằng, dùng nội dung sau `\hypertarget` làm reference và giữ nguyên key `bib:<key>`. |
| **Danh mục viết dạng văn bản** | Mục `References` hoặc `Bibliography` chứa các đoạn tác giả–năm hoặc nhãn như `[1]` và `\noindent[A]` | Khoanh vùng danh mục đến heading tiếp theo hoặc cuối tài liệu. Tách mục bằng dòng trống, `\newline\newline`, `\par\medskip` hoặc dòng bắt đầu bằng `\noindent[...]`. Giữ nhãn nếu có. Với mục tác giả–năm không có nhãn, tạo key `manual_<hash>` từ nội dung sau khi chuẩn hóa khoảng trắng. |

### Chạy lại các paper đang thuộc nhóm `manual_references`

Từ thư mục `Project_IntroData`, chạy lệnh sau để lấy danh sách ID từ `reference_processing_summary.json` trong thư mục cùng cấp có hậu tố `_reports`.

```powershell
python .\src\m2\reference_pipeline\main.py --manual-only --output ..\reference_output
```

Pipeline đọc nguồn theo phiên bản, trích xuất và dedup như lượt chạy toàn bộ. Paper có reference được chuyển sang `papers_with_ref`. Pipeline cập nhật `references.bib`, `cite_map.json`, `bibtex.jsonl`, thống kê và các báo cáo phục vụ việc chạy lại.

| Kiểu danh mục viết tay | Cách xử lý | Ví dụ |
| --- | --- | --- |
| Đoạn văn hoặc danh sách `\item` trong `hangref` | Tách theo ranh giới mục, nhận tên `Họ, T.` và năm đứng trước hoặc sau tiêu đề. | `2511-11913`, `2608-09864` |
| Mục đánh số `{1.}` hoặc có `\hypertarget{key}{}` | Giữ số thứ tự hoặc key. Hỗ trợ ngày dạng `(năm, tháng)` và locator như `Tạp chí, tập(số), trang`. | `2608-10858`, `2601-22386` |
| Danh mục thụt dòng và có phụ lục phía sau | Bỏ lệnh dàn trang như `\hangindent`, tách theo `\par\vspace`, dừng khi gặp heading phụ lục. | `2609-13864`, `2608-12717` |

### Chạy lại nhóm `unclassified`

Dùng danh sách paper thiếu reference trong báo cáo của lần chạy trước. Từ thư mục `Project_IntroData`, chạy lệnh sau.

```powershell
python -X utf8 .\src\m2\reference_pipeline\main.py --unclassified-only --output ..\reference_output
```

Pipeline đọc các bí danh trực tiếp của `\bibitem` bên trong `thebibliography`, ví dụ `\let\bi\bibitem`. Với danh mục viết tay, pipeline nhận heading có nhiều lệnh định dạng, danh sách đánh số, môi trường `references` và các khối BibLaTeX được nhúng trong TeX. Với `\input`, pipeline đọc file danh mục xác định được trong cùng phiên bản, kể cả khi file TeX dùng đuôi `.bib`. Các paper trích xuất được sẽ chuyển sang `papers_with_ref` và thống kê được cập nhật.

### Paper đã trích xuất theo từng cách

| Paper | Cách bắt | Reference sau dedup |
| --- | --- | ---: |
| `2511-16707` | CSL với `\CSLRightInline` | 25 |
| `2608-12575` | CSL chứa nội dung trực tiếp giữa các mốc `ref-<key>` | 8 |
| `2608-10216` | `\bibentry` tùy biến với mốc `bib:<key>` | 20 |
| `2511-14812` | Văn bản tách bằng `\newline\newline` | 6 |
| `2608-10560` | Văn bản tách bằng dòng trống ở cả hai phiên bản | 27 |
| `2609-14698` | Văn bản đánh nhãn bằng `\noindent[...]` | 4 |
| `2609-15919` | Văn bản tách bằng `\par\medskip` | 29 |
| `2511-12137` | `\bibitem{}` có key rỗng trong `thebibliography` | 6 |
| **Tổng** | **8 paper** | **125** |

### File xử lý và luồng chạy

- [reference_extractor.py](extraction/reference_extractor.py) chứa `extract_bibitems()`. Hàm nhận cả mục có key và mục rỗng trong `thebibliography`, rồi gọi extractor manual ở bước dự phòng trước khi dò văn bản tự do.
- [manual_reference_extractor.py](extraction/manual_reference_extractor.py) chứa `extract_manual_references()`, thử theo thứ tự CSL → `\bibentry` → danh mục dạng văn bản. Hàm `build_manual_reference()` giữ nội dung gốc, tách metadata theo mẫu nhận diện và sinh key `manual_<hash>` khi mục chưa có key.
- [reference_diagnostics.py](extraction/reference_diagnostics.py) dùng `iter_reference_sections()` để xác định ranh giới của danh mục dạng văn bản. File này cũng nhận diện `\bibitem{}` như một dấu hiệu của danh mục viết tay khi chẩn đoán paper có 0 reference.

Extractor giữ nội dung gốc của mỗi mục để parser xử lý metadata. Sau đó [main.py](main.py) đưa các mục qua chuẩn hóa và dedup của pipeline rồi ghi `references.bib`, `cite_map.json` và `bibtex.jsonl`.

Hai lượt chạy trên **8 paper thực** thu được **152 mục trước dedup** và **125 mục sau dedup**. Riêng `2511-12137` có **6 mục `\bibitem{}`** được trích xuất.

## Các file .bib khai báo có ký tự lạ đứng trước

2601-20042: được khai báo như 1@article 2@inprocess

2608-11492: được khai báo như "@article" "@misc"
