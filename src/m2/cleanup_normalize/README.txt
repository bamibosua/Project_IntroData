CLEANUP LATEX – CÁC BẢN SỬA VÀ BÁO CÁO

Các cú pháp đã hỗ trợ thêm:
- Khoảng trắng sau begin/end, ví dụ \end {eqnarray}.
- Tham số alignat/alignedat là một token không có ngoặc, ví dụ \begin{alignat}1.
- Alias khai báo macro có định nghĩa rõ ràng, ví dụ \newcommand{\nc}{\newcommand}.
  Giữ toàn bộ thân khai báo opaque, không đọc \begin{equation} trong đó như công thức đang chạy.
- Công thức inline mở bằng \( và đóng bằng $, hoặc ngược lại.
  Giữ nguyên dollar escaped và công thức con nằm trong nhóm có ngoặc.
- Giữ citation key và khai báo cột tabular/tabularx/array như metadata,
  không đọc dấu $ bên trong đó thành công thức trong văn bản.
- Mở rộng macro đóng toán có đúng khai báo \label{#1}\end{equation} hoặc
  môi trường toán khác. Hỗ trợ \newcommand và \def có một tham số bắt buộc;
  không suy đoán macro theo tên, không thực thi TeX hay macro tùy ý.
- Giữ nguyên code trong Verbatim, BVerbatim, LVerbatim, Highlighting và các môi
  trường được khai báo bằng lstnewenvironment/DefineVerbatimEnvironment.
  Dấu $SPECTER_WORK và $f trong shell script là dữ liệu literal, không phải toán.
- Bỏ nội dung môi trường comment tiêu chuẩn và khối \iffalse
  đóng đủ bằng \fi, không có nhánh else ở cấp ngoài. Không thực thi conditional
  tùy ý; khối thiếu điểm đóng hoặc có nesting chưa nhận diện vẫn cần kiểm tra.
  Tôn trọng includecomment và newenvironment/renewenvironment của comment.
- Bỏ đối số index khỏi nội dung; dollar trong index không phải toán của bài.
- Đọc khai báo rõ ràng đổi \(, \) thành \left(, \right), chỉ trong paper đó.
- Không tách paragraph tại dòng trống nằm bên trong công thức/code. Macro văn
  bản thông thường vẫn có thể chứa nhiều paragraph.
- Đọc nội dung bảng trong scalebox/resizebox; nhận ô toán rỗng $$ trước dấu &
  hoặc xuống hàng. Không suy đoán ô toán không rỗng bị thiếu dấu đóng.
- Giữ TikZ như nội dung đồ họa nguyên khối; nhận cách đóng equation* bằng \].
- texorpdfstring lấy đối số in trên bài; đối số bookmark PDF không vào elements.
- Bỏ onecolumn/twocolumn, hfill/vfill, lệnh page style và pagebreak kèm option;
  nội dung được in trong twocolumn[...] vẫn được giữ.
- Nhận newenvironment/renewenvironment có VerbatimEnvironment và cặp
  begin/end môi trường verbatim đã biết; giữ trọn khối thành listing.
- Nhận môi trường khai báo newtheorem trong preamble; bỏ vỏ begin/end và giữ
  tên tùy chọn, nội dung định lý và công thức. Không đoán theo tên môi trường.
- Bỏ vỏ/đối số bố cục của minipage, spacing, multicols, adjustwidth và các
  khung tcolorbox/mdframed/framed; hỗ trợ newtcolorbox không có tham số.
  Nội dung văn bản và công thức bên trong tiếp tục được xử lý bình thường.

SỬA SOURCE ĐÃ ĐỐI CHIẾU
- source_repairs.py chứa bản sửa riêng cho 2511.14048/v1 và v2: thêm dấu }
  bị thiếu trong định nghĩa vector mu. Đã đối chiếu downloaded ifacconf.tex
  và parsed merged.tex; chỉ áp dụng khi khớp chính xác đoạn lỗi đã xác nhận.
- Sửa trên bản xử lý sau khi cắt body_segment. Không đổi source gốc, hash đầu
  vào hay các tọa độ span; ghi before/after và vị trí gốc trong source_repairs
  của cleaned_nodes.json. Phiên bản này có trạng thái completed_with_warnings.
- Các công thức lỗi khác vẫn cần kiểm tra, không tự cân bằng mọi dấu ngoặc.
- 2511.13453/v1 có một ô Speed-up viết sai \(\simx: bản sửa riêng dùng mẫu
  \(\sim\)x của các ô liền kề, ghi rõ editorial correction trong source_repairs.
- 2601.20494/v3,v4: chuyển dấu } đóng đối số thứ tư của flux về trước dấu $.
  Đối chiếu khai báo flux có bốn tham số và numschemes2D.tex:730,731.
- 2601.18237/v1,v2,v3: sắp lại dấu $ quanh đối số bm trong tiêu đề section;
  giữ nguyên các ký hiệu và bold. Đối chiếu SUSY.tex:619,619,635.
  title_raw vẫn giữ nguyên; chỉ nội dung đã chuẩn hóa dùng tiêu đề được sửa.
- Các bản sửa này có phạm vi paper/version và chuỗi source chính xác; không
  chỉnh file tải về hoặc merged.tex. before/after, lý do và source_span gốc
  được lưu trong source_repairs, trạng thái completed_with_warnings.

SỬA RANH GIỚI CÔNG THỨC
- Công thức inline rỗng \(\) được bỏ, tránh chuyển thành $$ rồi đọc nhầm
  thành dấu mở display math ở lượt quét tiếp theo.
- Giữ control-space ở cuối công thức (backslash + khoảng trắng), tránh strip
  làm mất khoảng trắng rồi ghép thành \$ khi bọc lại bằng dollar.
- Chỉ bỏ qua option của row break khi nội dung là độ dài/length macro;
  không nuốt khoảng toán học dạng [a,b) và dấu đóng môi trường phía sau.

Không sửa file source gốc. Các body_segment span vẫn dùng tọa độ source gốc.
Cleanup không phải trình biên dịch TeX: trạng thái completed không thay thế kiểm tra PDF/log.
Ngoài mẫu macro đóng toán nêu trên, macro có tham số, scope hoặc conditional
phức tạp chưa được thực thi như TeX.

Kiểm thử từ thư mục gốc project:
  .\.venv\Scripts\python.exe -m unittest discover -s src/cleanup_normalize -p test_cleanup_leaves.py -v

Chạy lại các phiên bản đầu vào ok từng bị cleanup lỗi, xuất riêng kết quả phục hồi:
  .\.venv\Scripts\python.exe src/cleanup_normalize/audit_cleanup_failures.py --output-dir src/cleanup_normalize/data/cleanup_fix_review --export-recovered

Phạm vi audit lấy từ failed_records trong src/cleaned_structure/summary.json.
Với bộ parsing mới, chỉ định đúng summary và input khi audit:
python src/cleanup_normalize/audit_cleanup_failures.py --summary data/output/cleaned_structure/summary.json --input-root data/output/parsed_structure --output-dir src/cleanup_normalize/data/new_audit --export-recovered
Không bao gồm các outline có trạng thái partial/failed từ bước structure.
Dataset cleaned_structure và summary cũ chưa được thay thế bằng kết quả audit.

Trong data/cleanup_fix_review:
- audit.json: trạng thái từng phiên bản, số lượng, context, hash code cleanup.
- versions.csv: toàn bộ phiên bản đã kiểm tra và kết quả.
- unresolved_versions.csv: từng phiên bản còn lỗi, note, bằng chứng, file source và dòng.
- unresolved_papers.csv: gom các phiên bản và nhóm lỗi theo paper.
- README.txt: danh sách còn lỗi chia nhóm, có giải thích để đọc nhanh.
- recovered/<paper>/vN/cleaned_nodes.json: cây đã chạy được trong đợt kiểm tra.

Đọc cause_confidence để biết nguyên nhân đã xác minh hay mới là triệu chứng.
source_line có thể trỏ đầu context hoặc đầu body_segment; xem location_precision.
Không diễn giải mọi lỗi ghép dấu toán thành source LaTeX bị hỏng.
Khi chạy lại cùng output, audit.json là danh sách kết quả có hiệu lực; không gom
mọi file bằng glob từ thư mục recovered của nhiều lần chạy khác nhau.

KẾT QUẢ KIỂM TRA 53 PHIÊN BẢN CÒN LẠI
- data/remaining53_review/README.txt: kết quả, nguyên nhân và phạm vi kiểm tra.
- audit_final/audit.json: 53/53 chạy được, không còn ca chưa xử lý trong nhóm.
- source_repairs.csv: 5 phiên bản cần sửa cú pháp có ghi nhận; 48 phiên bản còn
  lại phục hồi nhờ sửa scanner/ngữ cảnh.
- audit_all220/audit.json: kiểm tra lại toàn bộ 220 lỗi cleanup đầu vào ok cũ.
- Output kiểm tra xuất riêng, chưa cập nhật dataset cleaned_structure chính.

Chạy lại toàn bộ cleanup để cập nhật dataset và summary chính:
  .\.venv\Scripts\python.exe src/cleanup_normalize/cleanup_leaves.py --input-root data/output/parsed_structure --output-dir data/output/cleaned_structure

GHI ĐÈ OUTPUT KHI CHẠY LẠI
- Không tạo cleaned_nodes.previous.json. Khi bắt đầu một batch, xóa các file
  backup đúng tên này trong cây paper/version của output_dir được chọn.
- Output cũ của phiên bản đang xử lý được bỏ trước khi chạy. Nếu thất bại,
  không giữ cleaned_nodes.json cũ làm kết quả mới; cleanup_run.json ghi failed.
- Kết quả mới được ghi qua file tạm rồi thay thế nguyên khối.
- data/layout_review/ chứa báo cáo rà lệnh/môi trường lọt vào paragraph,
  kiểm tra trên paper thật và output sửa riêng của 2511.11752/v1.

CHUẨN HÓA MACRO VĂN BẢN
- Thực hiện sau khi tạo cây, không thay đổi cách quét công thức, ID, parent,
  thứ tự hay source_segment_span. Không thay thế trong code listing hoặc math.
- Mở rộng macro không tham số có định nghĩa văn bản hằng trong preamble,
  ví dụ tool=ExpertAD, method=HemaHier. Hỗ trợ wrapper chữ và alias đơn giản;
  tôn trọng xspace và không để lại cặp ngoặc rỗng của lời gọi macro.
- Giữ nguyên macro có tham số, chưa biết, chu trình, nội dung toán, định nghĩa
  xung đột hoặc định nghĩa lại trong body. Không thực thi TeX tùy ý.
- url/nolinkurl thành URL thuần; href thành nhãn (URL) để không mất địa chỉ.
- Trong prose, chuyển escaped percent/ampersand/underscore/hash/dollar sang
  ký tự hiển thị. Công thức, citation key, tên file và verbatim giữ nguyên.
- text_macro_normalization trong output ghi định nghĩa đã resolve và số lượt
  thay thế, có tính cả paragraph/list aggregate và các sentence bên trong.
- Chi tiết ví dụ và kiểm tra: note.txt, data/macro_review/.

THÔNG TIN ĐẦU/CHÂN TRANG
- Loại toàn bộ lệnh và đối số của authorrunning/titlerunning,
  runningauthor/runningtitle, shortauthors/shorttitle, markright/markboth và
  fancyhead/fancyfoot/fancyhf/lhead/chead/rhead/lfoot/cfoot/rfoot.
- Dùng signature rõ ràng: markboth có hai đối số bắt buộc; fancyhdr có thể
  có một option trước đối số bắt buộc. Không bỏ mọi macro có chữ head/title.
- Bỏ ở bất kỳ đoạn nội dung nào, không chỉ phần đầu document. Nếu chỉ còn
  metadata, không tạo paragraph/sentence. Giữ văn bản theo sau, math và verbatim.
- Chi tiết và kiểm tra thực tế 2609.12835/v1: note.txt, data/header_review/.

Chạy thử riêng bài 2609.12835, xuất ra folder test tách biệt:
  python src/cleanup_normalize/cleanup_leaves.py --input-root data/output/parsed_structure/2609-12835 --output-dir data/output/cleanup-test-2609-12835
