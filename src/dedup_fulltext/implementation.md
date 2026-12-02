### Full-Text Content Deduplication & Hierarchy Assembly (`src/dedup_fulltext`)

The full-text deduplication module transforms cleaned per-version document trees (`cleaned_nodes.json`) from Milestone 2 into a unified, cross-version element store (`elements.jsonl`) and per-version parent-child edge table (`hierarchy.jsonl`), plus version coverage metadata (`coverage.jsonl`). Identical cleaned elements appearing across versions of the same publication share a single `element_id`, eliminating redundancy while keeping every version's tree reconstructible for Milestone 3 Parquet export and feature engineering.

The module relies **only on the Python standard library** (`psutil` is an optional fallback for Windows peak RSS measurement).

---

#### 1. Publication-Level Streaming & Deduplication Flow

The orchestrator (`runner.py`, `run_deduplication`) processes the corpus one publication at a time so memory stays bounded regardless of corpus size:

1. **Streaming Input Indexing (`loader.py`, `open_publications`):**
   - Accepts either a directory (`cleaned_structure/`) or a `.zip` archive (`cleaned_structure.zip`) containing `<publication_key>/v<N>/cleaned_nodes.json` (auto-detected via `default_input()`).
   - Indexes paths using `PUB_VER_RE` (`(?:^|/)([^/]+)/v(\d+)/cleaned_nodes\.json$`), supporting any publication key name and optional wrapper folders in archives, and yields `(publication_key, [version_docs sorted by version])` lazily one publication at a time.
   - The version number from the directory path is treated as authoritative (`doc["version"] = version`).
2. **Lazy Citation-Key Map Lookup (`loader.py`, `CiteMapStore`):**
   - Supports three input modes for `--cite-map`:
     - A per-paper directory containing `<pub>/cite_map.json` (automatically unwrapping a single outer folder such as `reference_output/`).
     - A `.zip` archive containing `.../<pub>/cite_map.json` (e.g., `reference_output.zip`), indexed once and read lazily per publication.
     - A legacy single global JSON file `{ "<arxiv_id>": { "<old_key>": "<canonical_key>" } }`.
   - `_extract_paper_cite_map()` handles wrapped schemas (`{"schema_version": 1, "cite_map": {...}}`), ID-keyed per-paper JSONs (`{"2511.11709": {...}}`), and flat mappings, stripping identity entries (`k == v`) so publications with no renamed keys incur zero citation-rewriting overhead.
3. **Cross-Version Element Resolution (`engine.py`, `deduplicate_publication`):**
   - Versions of a publication are processed in ascending version order (`v1`, `v2`, ...).
   - Each `ok` version creates its own `document` root (`<pub_key>#root<version>`), sorts its nodes by `m2_traversal_index`, resolves every node to an `element_id`, and emits one `(arxiv_id, version, element_id, parent_id)` edge per non-root node into `hierarchy`.
4. **Batched Shards & Atomic Final Assembly (`runner.py`, `_ShardWriter` & `_concat`):**
   - Publications are streamed into checkpoint shards of `--batch-size` (default `500`) under `<output>/_shards/shard_XXXXX.{elements,hierarchy,coverage}.jsonl`.
   - Each shard writes to `.tmp` files, flushes + `fsync`s, atomically replaces the shard tables, and commits `shard_XXXXX.stats.json` last.
   - Once all shards complete, `_concat()` atomically merges them into `elements.jsonl`, `hierarchy.jsonl`, and `coverage.jsonl`, deletes `_shards/` (unless `--keep-shards`), and writes `dedup_summary.json`.

---

#### 2. Normalization, Citation Rewriting & Matching Rules

Matching operates in two distinct layers (`normalize.py` and `engine.py`) so stored text remains readable while formatting discrepancies never split identical content:

- **Citation Key Rewriting (`rewrite_citations`):**
  - Executed **before** canonical matching and storage using `CITE_CMD_RE`: matches LaTeX citation commands whose name contains `cite` (`\cite`, `\citep`, `\citet`, `\citeyearpar`, `\citenum`, `\supercite`, `\footcite`, `\parencite`, `\textcite`, `\autocite`, `\nocite`, `\Citet*`, etc., with up to two optional `[...]` arguments, explicitly excluding `\bibcite`).
  - Replaces deprecated keys with their unified `canonical_key` from reference deduplication and deduplicates repeated keys inside the same `\cite{...}` command. This ensures both cross-version matching when only citation keys changed and referential integrity with the `bibtex` table.
- **Kind-Aware Storage Cleanup (`tidy_content`) & Match Key (`match_key`):**
  - **Prose (`heading`, `sentence`, uncompacted text):** collapses all whitespace runs (including NBSP) to single spaces for storage (`keep_layout=False`); `match_key(..., fold=True)` additionally applies Unicode `NFKC` normalization (folding ligatures and full-width forms), strips zero-width/invisible characters, and normalizes comma spacing inside `\cite{a, b}` $\to$ `\cite{a,b}`.
  - **LaTeX-heavy kinds (`RAW_KINDS = {"block_formula", "figure", "table"}`):** preserves line breaks in stored `content` (`keep_layout=True`) and **disables `NFKC` folding** (`fold=False`) so distinct mathematical symbols (e.g., superscript `²` vs digit `2`) are never conflated.
  - **Table Promotion (`effective_kind`):** upstream cleanup encodes tables as `kind="figure"` with `subtype="table"`; `effective_kind()` promotes them to `kind="table"` with prefix `tab`.
- **Occurrence-Indexed Cross-Version Sharing (`assign`):**
  - Maintains `pool[(kind, key)] -> [element_id_1, element_id_2, ...]` across versions and `occurrence[(kind, key)]` per version.
  - Within a single version, repeated identical texts keep distinct `element_id`s; across versions, the $k$-th occurrence in version $v$ reuses the $k$-th `element_id` created in earlier versions.
- **Container Compaction (`compact_containers=True` by default):**
  - `paragraph`, `list`, and `item` nodes (`CONTAINER_KINDS`) that have child nodes resolve their children first (bottom-up), store `content=""`, and match across versions by `(kind, tuple(child_element_ids))` instead of repeating child prose up to four times.
  - Passing `--keep-container-text` disables compaction and stores full text on container nodes.

---

#### 3. Handling Edge Cases & Structural Safeguards

| Edge Case | Detection Mechanism | Handling & Logged Metric |
| :--- | :--- | :--- |
| **Empty / Non-TeX Versions** | `status != "ok"` or no non-document nodes | Recorded in `coverage.jsonl` with `status` (`"empty"` or upstream status) and `nodes = 0` rather than skipped; no `#root<v>` added to `elements`. |
| **Duplicate Version Numbers** | `version in seen_versions` | Keeps the first document (preventing `#root<v>` collision), marks subsequent copy `"duplicate_skipped"`, increments `duplicate_versions_skipped`. |
| **Empty / Whitespace-Only Content** | `key_text == ""` | Never shared across versions; always allocates a fresh `element_id` via `new_element()`. |
| **Parent-Child Cycles in Input** | `node_id in visiting` during recursive container resolution | Breaks the cycle safely without `RecursionError` and falls back to resolving the node by its text content. |
| **Orphan Nodes / Missing Parents** | `parent is None` (non-root) or `parent_id` not in `local` | Skips invalid edge and increments `orphan_edges_skipped` so `hierarchy` never emits dangling foreign keys. |
| **Cleanup Leaf Count Discrepancy** | `doc["total_leaves"] != counted leaves` | Flags `leaf_mismatch = True` in `coverage.jsonl` and increments `leaf_count_mismatch_versions`. |
| **Unknown Node Kinds** | `kind not in KIND_PREFIX` | Still preserved using fallback prefix `el` and tracked in `unknown_kinds` for auditing. |
| **Interrupted Runs / Config Mismatch** | `run_meta.json` (`input`, `limit`, `cite_map_sha256`, `compact_containers`) | Automatically resumes after the last valid shard (`*.stats.json`); raises an error if settings changed unless `--restart` is passed; `--limit N` writes to `<output>/limit_<N>/` to protect full runs. |

---

#### 4. Execution Audit Logging & Output Tables

All outputs are written atomically (`tmp` + `fsync` + `os.replace`) into `--output` (default `data/output/dedup_fulltext/`):

1. **`elements.jsonl`:** One row per distinct element across versions of a publication:
   `{"element_id": "2511-11709#s1", "arxiv_id": "2511.11709", "kind": "sentence", "content": "..."}`.
2. **`hierarchy.jsonl`:** One row per node-parent edge per version in document traversal order:
   `{"arxiv_id": "2511.11709", "version": 1, "element_id": "2511-11709#s1", "parent_id": "2511-11709#p1"}`.
3. **`coverage.jsonl`:** Per-publication inventory recording `version_count`, `ok_versions`, `empty_versions`, and per-version `nodes`, `edges`, `reused_from_earlier_versions`, `leaves`, `leaves_expected`, and `leaf_mismatch`.
4. **`dedup_summary.json`:** Corpus-wide performance and deduplication report containing:
   - Timing & memory: `total_wall_time_sec`, `processing_time_sec_cumulative` (summed across shards, including resumed runs), `avg_time_per_publication_ms`, `peak_rss_mb` (OS-level RSS via `resource.getrusage` on POSIX or `psutil` `peak_wset` on Windows), `resumed_publications`.
   - `coverage`: total publications, multi-version publications (`>= 2` parsed versions), parsed vs. empty versions, `duplicate_versions_skipped`, `orphan_edges_skipped`, `leaf_count_mismatch_versions`, `unknown_kinds`.
   - `all_publications` and `multi_version_publications` (`_Totals.report()`): `nodes_before`, `nodes_after`, `nodes_removed`, `node_reduction_pct`, `leaves_before`, `leaves_after`, `leaves_removed`, `leaf_reduction_pct`, `hierarchy_edges`, and per-kind breakdown (`by_kind`).
   - `storage`: `elements_jsonl_bytes`, `hierarchy_jsonl_bytes`, `coverage_jsonl_bytes`, `total_output_bytes` (sum of all three tables), and `total_output_human`.

---

#### 5. Distinctive Engineering Highlights

- **Exact Tree Reconstruction via Occurrence Indexing (`occurrence[key]`):** Sharing elements only *across* versions (matching the $k$-th occurrence in version $v$ to the $k$-th occurrence in earlier versions) prevents duplicate `(arxiv_id, version, element_id, parent_id)` edges in `hierarchy.jsonl` when a sentence repeats within the same paragraph or list—guaranteeing compatibility with Milestone 3 SQLite primary-key validation (`PRIMARY KEY(aid, version, id, parent)`).
- **Zero-Order-Column Sibling Preservation:** Because the Milestone 2/3 `hierarchy` schema has no explicit `order` column, sorting by `m2_traversal_index` and streaming rows sequentially encodes sibling order purely in **row order**.
- **Kind-Aware Normalization (`fold=False` for `RAW_KINDS`):** Applies aggressive Unicode NFKC folding to prose to maximize true-positive deduplication while protecting LaTeX formulas, figures, and tables from lossy compatibility decomposition.
- **Container Compaction (`compact_containers=True`):** Matching `paragraph`/`list`/`item` containers by their resolved tuple of child `element_id`s cuts `elements.jsonl` storage roughly in half without losing any text (all text remains in the leaf nodes).
- **Low-Memory Streaming + Lazy Cite-Map Store:** Reading one publication at a time from either folders or `.zip` archives (for both `cleaned_structure` and `reference_output`) keeps RAM flat even over 20,000+ publications.
- **Crash-Safe Sharded Resume with Config Guard:** A shard is valid only once its `.stats.json` commits last, and `run_meta.json` hashes input settings (including `cite_map_sha256` and `compact_containers`) so resuming with mismatched flags can never corrupt tables.

---

#### 6. Strengths & Limitations

##### Strengths
- **Schema & Integrity Guaranteed:** Strictly matches the `elements` and `hierarchy` specifications in `parsing.md` and `matching.md`, with zero orphan foreign keys and guaranteed unique primary keys per publication and version.
- **Zero External Dependencies & Portable:** Pure standard library implementation runs identically on Linux/Google Colab CPU and Windows with minimal memory footprint.
- **Transparent Diagnostics & Dual Reporting:** Separates `all_publications` from `multi_version_publications` (`>= 2` parsed versions) so deduplication ratios are not diluted by single-version papers, and automatically audits leaf-count mismatches and orphan edges.
- **Flexible Citation-Map Ingestion:** Works seamlessly with per-paper `reference_output/<pub>/cite_map.json` directories, zipped `reference_output.zip`, and legacy global JSON maps.

##### Limitations
- **Single-Process Execution in Standalone CLI:** `python -m dedup_fulltext` processes publications sequentially in one process (parallel multi-worker execution is handled at the pipeline level in `src/run_m2.py`).
- **Occurrence-Shift Sensitivity under `compact_containers=True`:** If a later version deletes an earlier copy of a repeated sentence, the remaining copy shifts occurrence index and receives an earlier `element_id`, which can cause its parent container's `child_ids` tuple to differ and allocate a new container ID (the reconstructed tree remains exact, with a minor reduction in container deduplication on that edge case).
- **Empty `content` on Compacted Containers:** By default (`compact_containers=True`), container nodes with children store `content = ""`; downstream tasks needing paragraph-level raw text directly from `elements` without reconstructing from `hierarchy` must pass `--keep-container-text`.
- **Multi-Group BibLaTeX Commands & Unsorted Cite Lists:** `CITE_CMD_RE` rewrites only the first braced group in multi-group commands such as `\cites{a}{b}`, and `match_key()` normalizes spacing in `\cite{a, b}` without sorting keys (`\cite{a,b}` vs `\cite{b,a}` remain distinct).
- **Directory Fingerprint Does Not Hash Individual Files:** When `--cite-map` points to a directory, `_cite_map_fingerprint()` records `"dir:<resolved_path>"` for speed rather than hashing 20,000 individual `cite_map.json` files; editing a per-paper `cite_map.json` in place requires `--restart` to invalidate prior shards.
- **`document` Roots Excluded from `nodes_before` / `nodes_after`:** Summary node counts intentionally exclude per-version `#root<v>` nodes (which are never deduplicated), so total lines in `elements.jsonl` equal `nodes_after + versions_with_elements`.

---

### Phiên bản Tiếng Việt — Khử trùng lặp Nội dung Toàn văn & Dựng Cây Phân cấp (`src/dedup_fulltext`)

Module khử trùng lặp toàn văn chuyển đổi các cây tài liệu đã làm sạch theo từng version (`cleaned_nodes.json`) từ Milestone 2 thành kho phần tử dùng chung qua các version (`elements.jsonl`) và bảng cạnh cha–con theo từng version (`hierarchy.jsonl`), kèm bảng thống kê độ phủ (`coverage.jsonl`). Các phần tử sau khi làm sạch giống hệt nhau giữa các version của cùng một bài báo sẽ dùng chung một `element_id`, giảm tối đa dư thừa nhưng vẫn dựng lại nguyên vẹn cây của từng version cho việc xuất Parquet và tạo đặc trưng ở Milestone 3.

Module này **chỉ sử dụng thư viện chuẩn của Python** (`psutil` chỉ là tùy chọn dự phòng để đo Peak RSS trên Windows).

---

#### 1. Luồng Đọc Luồng (Streaming) & Khử trùng lặp theo Bài báo

Bộ điều phối (`runner.py`, `run_deduplication`) xử lý lần lượt từng bài báo một để giữ mức sử dụng RAM luôn thấp bất kể quy mô tập dữ liệu:

1. **Lập chỉ mục đầu vào dạng luồng (`loader.py`, `open_publications`):**
   - Nhận cả thư mục (`cleaned_structure/`) lẫn tệp `.zip` (`cleaned_structure.zip`) chứa `<publication_key>/v<N>/cleaned_nodes.json` (tự dò mặc định qua `default_input()`).
   - Quét đường dẫn bằng `PUB_VER_RE` (`(?:^|/)([^/]+)/v(\d+)/cleaned_nodes\.json$`), hỗ trợ mọi tên thư mục bài báo và thư mục bọc ngoài trong file zip, đồng thời trả về `(publication_key, [version_docs đã sắp xếp theo version])` theo từng bài.
   - Số version trên đường dẫn thư mục là chuẩn ưu tiên (`doc["version"] = version`).
2. **Tra cứu bảng đổi tên Citation Key lười (Lazy) (`loader.py`, `CiteMapStore`):**
   - Hỗ trợ cả 3 dạng đầu vào cho `--cite-map`:
     - Thư mục chứa `<pub>/cite_map.json` theo từng bài báo (tự bóc nếu bọc thêm 1 thư mục ngoài như `reference_output/`).
     - Tệp `.zip` chứa `.../<pub>/cite_map.json` (như `reference_output.zip`), lập chỉ mục 1 lần và chỉ đọc tệp của đúng bài đang xử lý.
     - Tệp JSON tổng kiểu cũ `{ "<arxiv_id>": { "<old_key>": "<canonical_key>" } }`.
   - `_extract_paper_cite_map()` tự nhận diện cả dạng bọc schema (`{"schema_version": 1, "cite_map": {...}}`), dạng theo ID bài báo (`{"2511.11709": {...}}`), và dạng phẳng, đồng thời loại bỏ các cặp không đổi (`k == v`) để không tốn chi phí đổi tên khi bài không có key nào thay đổi.
3. **Phân giải phần tử qua các version (`engine.py`, `deduplicate_publication`):**
   - Duyệt các version của bài báo theo thứ tự tăng dần (`v1`, `v2`, ...).
   - Mỗi version `ok` tạo 1 gốc `document` riêng (`<pub_key>#root<version>`), sắp xếp các node theo `m2_traversal_index`, ánh xạ từng node sang `element_id`, và sinh 1 cạnh `(arxiv_id, version, element_id, parent_id)` cho mỗi node không phải gốc vào `hierarchy`.
4. **Chia lô Shard & Ghép bảng Nguyên tử (`runner.py`, `_ShardWriter` & `_concat`):**
   - Ghi dữ liệu theo từng lô `--batch-size` (mặc định `500` bài) vào `<output>/_shards/shard_XXXXX.{elements,hierarchy,coverage}.jsonl`.
   - Mỗi shard ghi ra tệp `.tmp`, gọi `flush` + `fsync`, đổi tên nguyên tử sang file shard, và chỉ ghi `shard_XXXXX.stats.json` sau cùng để đánh dấu shard hoàn chỉnh.
   - Khi xong tất cả các shard, `_concat()` ghép nguyên tử thành `elements.jsonl`, `hierarchy.jsonl`, `coverage.jsonl`, xóa `_shards/` (trừ khi bật `--keep-shards`) và ghi `dedup_summary.json`.

---

#### 2. Quy tắc Chuẩn hóa, Đổi tên Trích dẫn & So khớp

Quá trình so khớp tách làm 2 tầng (`normalize.py` và `engine.py`) để nội dung lưu trữ vẫn dễ đọc trong khi các sai khác định dạng nhỏ không làm tách nhầm phần tử giống nhau:

- **Đổi tên Citation Key (`rewrite_citations`):**
  - Chạy **trước** khi tạo khóa so khớp và lưu trữ bằng `CITE_CMD_RE`: bắt mọi lệnh trích dẫn LaTeX có chứa `cite` trong tên (`\cite`, `\citep`, `\citet`, `\citeyearpar`, `\citenum`, `\supercite`, `\footcite`, `\parencite`, `\textcite`, `\autocite`, `\nocite`, `\Citet*`... kèm tối đa 2 tham số tùy chọn `[...]`, loại trừ `\bibcite`).
  - Thay các key cũ bằng `canonical_key` thống nhất từ bước dedup reference và bỏ key trùng bên trong cùng một lệnh `\cite{...}`. Nhờ đó các câu chỉ khác tên key trích dẫn giữa các version vẫn khớp thành 1 phần tử, đồng thời giữ toàn vẹn khóa liên kết với bảng `bibtex`.
- **Làm sạch lưu trữ theo loại node (`tidy_content`) & Khóa so khớp (`match_key`):**
  - **Văn xuôi (`heading`, `sentence`, nội dung văn bản):** gộp mọi chuỗi khoảng trắng (kể cả NBSP) thành 1 dấu cách khi lưu (`keep_layout=False`); `match_key(..., fold=True)` áp dụng thêm chuẩn hóa Unicode `NFKC` (gộp ký tự ghép chữ/full-width), xóa ký tự ẩn không độ rộng, và chuẩn hóa khoảng trắng quanh dấu phẩy trong `\cite{a, b}` $\to$ `\cite{a,b}`.
  - **Phần tử giàu LaTeX (`RAW_KINDS = {"block_formula", "figure", "table"}`):** giữ nguyên ngắt dòng trong `content` lưu trữ (`keep_layout=True`) và **tắt chuẩn hóa `NFKC`** (`fold=False`) để không gộp nhầm các ký hiệu toán khác nghĩa (ví dụ số mũ `²` với chữ số `2`).
  - **Tách riêng loại bảng (`effective_kind`):** bước cleanup lưu bảng dưới dạng `kind="figure"` kèm `subtype="table"`; `effective_kind()` nâng thành `kind="table"` với tiền tố ID `tab`.
- **Chia sẻ theo số lần xuất hiện giữa các version (`assign`):**
  - Duy trì `pool[(kind, key)] -> [element_id_1, element_id_2, ...]` xuyên suốt các version và bộ đếm `occurrence[(kind, key)]` riêng trong từng version.
  - Trong *cùng một version*, các câu giống nhau vẫn giữ `element_id` riêng; giữa *các version khác nhau*, lần xuất hiện thứ $k$ ở version $v$ tái sử dụng `element_id` thứ $k$ đã tạo ở các version trước.
- **Rút gọn Container (`compact_containers=True` mặc định):**
  - Các node vỏ `paragraph`, `list`, `item` (`CONTAINER_KINDS`) có node con sẽ phân giải các con trước (từ dưới lên), lưu `content=""`, và so khớp giữa các version dựa trên `(kind, tuple(child_element_ids))` thay vì lưu lặp lại nội dung văn bản con tới 4 lần.
  - Truyền cờ `--keep-container-text` để tắt rút gọn và lưu toàn văn trên cả node container.

---

#### 3. Xử lý Trường hợp Biên & Cơ chế Bảo vệ Cấu trúc

| Trường hợp biên | Cách phát hiện | Cách xử lý & Chỉ số ghi nhận |
| :--- | :--- | :--- |
| **Version rỗng / không có TeX** | `status != "ok"` hoặc không có node nội dung ngoài `document` | Ghi nhận vào `coverage.jsonl` với `status` (`"empty"` hoặc trạng thái đầu vào) và `nodes = 0`, không bỏ qua; không tạo `#root<v>` trong `elements`. |
| **Trùng số hiệu version** | `version in seen_versions` | Giữ bản đầu tiên (tránh xung đột `#root<v>`), gắn nhãn bản sau là `"duplicate_skipped"`, tăng `duplicate_versions_skipped`. |
| **Nội dung rỗng / chỉ có khoảng trắng** | `key_text == ""` | Không bao giờ chia sẻ giữa các version; luôn cấp `element_id` mới qua `new_element()`. |
| **Chu trình cha–con trong dữ liệu đầu vào** | `node_id in visiting` khi đệ quy phân giải container | Ngắt vòng lặp an toàn tránh `RecursionError` và chuyển sang phân giải node theo nội dung văn bản. |
| **Node mồ côi / thiếu node cha** | `parent is None` (không phải gốc) hoặc `parent_id` không có trong `local` | Bỏ qua cạnh lỗi và tăng `orphan_edges_skipped` để `hierarchy` không chứa khóa ngoại treo. |
| **Lệch số lượng lá so với Cleanup** | `doc["total_leaves"] != số lá thực đếm` | Gắn cờ `leaf_mismatch = True` trong `coverage.jsonl` và tăng `leaf_count_mismatch_versions`. |
| **Loại node lạ** | `kind not in KIND_PREFIX` | Vẫn giữ lại với tiền tố dự phòng `el` và ghi nhận trong `unknown_kinds` để kiểm tra. |
| **Ngắt giữa chừng / Lệch cấu hình** | `run_meta.json` (`input`, `limit`, `cite_map_sha256`, `compact_containers`) | Tự động resume sau shard hợp lệ cuối (`*.stats.json`); báo lỗi nếu đổi cấu hình trừ khi dùng `--restart`; `--limit N` ghi riêng vào `<output>/limit_<N>/` để bảo vệ bản chạy full. |

---

#### 4. Nhật ký Kiểm toán Thực thi & Bảng Đầu ra

Mọi đầu ra đều được ghi nguyên tử (`tmp` + `fsync` + `os.replace`) vào `--output` (mặc định `data/output/dedup_fulltext/`):

1. **`elements.jsonl`:** Mỗi phần tử duy nhất trên mọi version của một bài báo là 1 dòng:
   `{"element_id": "2511-11709#s1", "arxiv_id": "2511.11709", "kind": "sentence", "content": "..."}`.
2. **`hierarchy.jsonl`:** Mỗi cạnh cha–con của từng version là 1 dòng theo đúng thứ tự duyệt tài liệu:
   `{"arxiv_id": "2511.11709", "version": 1, "element_id": "2511-11709#s1", "parent_id": "2511-11709#p1"}`.
3. **`coverage.jsonl`:** Bảng kiểm kê theo từng bài báo gồm `version_count`, `ok_versions`, `empty_versions`, và chi tiết từng version (`nodes`, `edges`, `reused_from_earlier_versions`, `leaves`, `leaves_expected`, `leaf_mismatch`).
4. **`dedup_summary.json`:** Báo cáo hiệu năng và thống kê khử trùng lặp toàn tập dữ liệu gồm:
   - Thời gian & bộ nhớ: `total_wall_time_sec`, `processing_time_sec_cumulative` (cộng dồn trên mọi shard kể cả các lần resume), `avg_time_per_publication_ms`, `peak_rss_mb` (RSS thực tế mức OS qua `resource.getrusage` trên POSIX hoặc `psutil` `peak_wset` trên Windows), `resumed_publications`.
   - `coverage`: tổng số bài báo, số bài nhiều version (`>= 2` version đã parse), số version có nội dung / rỗng, `duplicate_versions_skipped`, `orphan_edges_skipped`, `leaf_count_mismatch_versions`, `unknown_kinds`.
   - `all_publications` và `multi_version_publications` (`_Totals.report()`): `nodes_before`, `nodes_after`, `nodes_removed`, `node_reduction_pct`, `leaves_before`, `leaves_after`, `leaves_removed`, `leaf_reduction_pct`, `hierarchy_edges`, và phân rã theo từng loại (`by_kind`).
   - `storage`: `elements_jsonl_bytes`, `hierarchy_jsonl_bytes`, `coverage_jsonl_bytes`, `total_output_bytes` (tổng cả 3 bảng), và `total_output_human`.

---

#### 5. Những Điểm Kỹ thuật Đặc biệt

- **Tái dựng cây chính xác nhờ chỉ số lần xuất hiện (`occurrence[key]`):** Chỉ chia sẻ phần tử *giữa các version* (khớp lần thứ $k$ của version sau với lần thứ $k$ của version trước) giúp tránh phát sinh các cạnh `(arxiv_id, version, element_id, parent_id)` trùng lặp trong `hierarchy.jsonl` khi một câu lặp lại trong cùng đoạn/danh sách — đảm bảo tương thích tuyệt đối với bước kiểm tra khóa chính SQLite ở Milestone 3 (`PRIMARY KEY(aid, version, id, parent)`).
- **Bảo toàn thứ tự anh em không cần cột `order`:** Do schema `hierarchy` của Milestone 2/3 không có cột thứ tự, việc sắp xếp theo `m2_traversal_index` và ghi tuần tự giúp mã hóa thứ tự anh em hoàn toàn thông qua **thứ tự dòng**.
- **Chuẩn hóa phân biệt theo loại node (`fold=False` cho `RAW_KINDS`):** Dùng NFKC cho văn xuôi để tăng tối đa khả năng phát hiện câu trùng, nhưng bảo vệ công thức toán, hình và bảng khỏi bị gộp sai ký hiệu.
- **Rút gọn Container (`compact_containers=True`):** So khớp `paragraph`/`list`/`item` theo bộ `element_id` con đã phân giải giúp giảm xấp xỉ một nửa dung lượng `elements.jsonl` mà không làm mất chữ (toàn bộ chữ nằm ở các node lá).
- **Đọc luồng tiết kiệm RAM + Tra cứu `CiteMapStore` lười:** Đọc từng bài một từ cả thư mục lẫn `.zip` (cho cả `cleaned_structure` và `reference_output`) giữ RAM phẳng ngay cả trên 20.000+ bài báo.
- **Resume an toàn theo Shard có kiểm tra cấu hình:** Một shard chỉ hợp lệ sau khi `.stats.json` được ghi cuối cùng, và `run_meta.json` kiểm tra cấu hình chạy (`cite_map_sha256`, `compact_containers`...) để tránh ghép nhầm kết quả từ hai cấu hình khác nhau.

---

#### 6. Điểm mạnh & Điểm yếu

##### Điểm mạnh
- **Đảm bảo Schema & Toàn vẹn dữ liệu:** Khớp hoàn toàn đặc tả bảng `elements` và `hierarchy` trong `parsing.md` và `matching.md`, không phát sinh khóa ngoại mồ côi và đảm bảo khóa chính duy nhất theo từng bài và từng version.
- **Không phụ thuộc thư viện ngoài & Đa nền tảng:** Thuần thư viện chuẩn Python, chạy ổn định như nhau trên Linux/Google Colab CPU và Windows với lượng RAM rất thấp.
- **Báo cáo tách bạch & Tự kiểm chéo:** Tách riêng thống kê `all_publications` và `multi_version_publications` (`>= 2` version) để tỷ lệ giảm trùng lặp không bị loãng bởi các bài chỉ có 1 version, đồng thời tự đối soát số lượng lá và cạnh mồ côi.
- **Linh hoạt nguồn `cite_map`:** Nhận trực tiếp cả thư mục `reference_output/<pub>/cite_map.json`, file nén `reference_output.zip` lẫn file JSON tổng cũ.

##### Điểm yếu / Hạn chế
- **Chạy đơn tiến trình ở chế độ CLI độc lập:** `python -m dedup_fulltext` xử lý tuần tự trong 1 tiến trình (việc chạy song song nhiều worker được điều phối ở tầng pipeline `src/run_m2.py`).
- **Nhạy cảm dịch chỉ số `occurrence` dưới `compact_containers=True`:** Nếu version sau xóa một câu lặp ở đầu bài, câu lặp phía sau sẽ dịch chỉ số `occurrence` và lấy `element_id` sớm hơn, có thể làm tuple `child_ids` của container cha đổi và cấp `element_id` mới cho container (cây tái dựng vẫn đúng 100%, chỉ giảm nhẹ tỷ lệ gộp container trong trường hợp hiếm này).
- **`content` rỗng ở các Container rút gọn:** Mặc định (`compact_containers=True`), các container có con lưu `content = ""`; tác vụ phía sau nếu muốn đọc thẳng toàn văn cấp đoạn từ `elements` mà không ghép qua `hierarchy` cần truyền `--keep-container-text`.
- **Lệnh BibLaTeX nhiều nhóm ngoặc & Thứ tự key trong `\cite`:** `CITE_CMD_RE` mới đổi key ở nhóm `{...}` đầu của các lệnh nhiều nhóm như `\cites{a}{b}`, và `match_key()` chỉ chuẩn hóa khoảng trắng trong `\cite{a, b}` mà không sắp xếp lại thứ tự key (`\cite{a,b}` và `\cite{b,a}` vẫn coi là khác nhau).
- **Dấu vân tay thư mục không băm từng file nhỏ:** Khi `--cite-map` trỏ tới thư mục, `_cite_map_fingerprint()` chỉ lưu `"dir:<resolved_path>"` cho nhanh thay vì băm 20.000 file `cite_map.json`; nếu sửa trực tiếp file bên trong thư mục đó cần truyền `--restart` để chạy lại.
- **Loại trừ node `document` khỏi `nodes_before` / `nodes_after`:** Bộ đếm tổng kết cố ý không đếm node gốc `#root<v>` (vốn không bao giờ dedup), nên tổng số dòng trong `elements.jsonl` bằng `nodes_after + versions_with_elements`.
