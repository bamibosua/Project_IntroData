### 2. Module 2: Full-Text Source Download & Selective Extraction (`src/downloader`)

The full-text source downloader fetches raw LaTeX source archives for every `(paper, version)` pair discovered in Module 1, inspects and unpacks them **entirely in memory**, and persists only the text files required by downstream parsing and reference extraction. Heavy binary assets (figures, PDFs, build artifacts) never reach the disk.

#### 2.1. Version-Level Source Download Flow

The orchestrator (`runner.py`, `_engine`) supports both **batch execution** (`download_corpus`, reading `data/input/papers_index.json` validated by `index.py`) and **live streaming execution** (`download_stream`, consuming `(arxiv_id, versions)` tuples from entry discovery as they arrive):

1. **Per-Version Resume Filtering (`_todo_versions`):** For each publication, the downloader checks `download_status.json` and schedules only versions that are not yet complete and have not exhausted permanent-error attempts (`MAX_VERSION_ATTEMPTS = 3`). Legacy `success` records written before conditional `.bbl` support are checked on disk (`_may_need_bbl`) and re-fetched only when no `.bib`, `.bbl`, or inline `\bibitem` exists.
2. **Two-Tier Concurrency (`net_pool` + `ext_pool`):**
   - `net_pool` (`ThreadPoolExecutor`, default `DEFAULT_CONNECTIONS = 8`) runs `fetch_single_version_task` to overlap network latency across versions.
   - `ext_pool` (`ThreadPoolExecutor`, default `workers = 8`) runs `extract_paper_to_existing_folders` to collect a paper's version futures, unpack archives in RAM, and write filtered files into `data/output/papers/<YYMM-NNNNN>/<vN>/`.
   - A bounded sliding window (`window = max(workers * 2, connections)`) applies backpressure via `wait(..., return_when=FIRST_COMPLETED)` so in-flight memory remains flat.
3. **HTTP Fetching, Rate Pacing & Cooldown (`client.py`, `FastArxivClient`):**
   - Primary endpoint: `https://export.arxiv.org/src/{id}v{n}`, alternating with fallback `https://export.arxiv.org/e-print/{id}v{n}` on retries (up to `MAX_FETCH_ATTEMPTS = 7`).
   - Each worker thread reuses its own `threading.local()` Keep-Alive `requests.Session` (`HTTPAdapter(pool_connections=2, pool_maxsize=2)`) with a fixed, honest `User-Agent` (optionally extended with `--contact-email`).
   - All threads pass through a single global pacing gate (`_wait_rate_slot`), enforcing `DEFAULT_DELAY = 0.6s` (configurable via `--delay`, e.g., `--delay 3` for strict 3-second etiquette), adaptive `429`/`403` backoff, and a 5-paper `403` circuit breaker (detailed in Section 2.2).
   - **HTTP 404 Distinction:** Returns a dedicated sentinel payload (`_NOT_FOUND_PAYLOAD`) instead of retrying, keeping missing versions distinguishable from genuine PDF-only submissions.
4. **Post-Crawl Audit & Recovery (`audit.py`):** Unless `--skip-audit` is set, `run_audit()` scans all processed publications after the main pass, detects any version that is still retryable or missing its folder on disk, and re-fetches them in bounded parallel batches (`RECOVERY_BATCH = 16`) with a circuit breaker (`AUDIT_MAX_CONSECUTIVE_FAILURES = 10`).

---

#### 2.2. Rate-Limiting Strategy, Concurrency & arXiv Etiquette

The course brief notes arXiv's general API etiquette (waiting at least 3 seconds between successive calls with a single connection), while permitting controlled multi-threading and adaptive retry within Google Colab's runtime constraints as long as requests remain polite and avoid server bans. The downloader is designed to balance **full configurability** with **practical throughput and strict self-throttling**:

- **Fully Configurable Pacing (`--delay`, `--connections`):** Both the global request spacing (`DEFAULT_DELAY = 0.6s`) and in-flight concurrency (`DEFAULT_CONNECTIONS = 8`) are exposed as CLI flags in `cli.py`. Passing `--delay 3 --connections 1` immediately enforces strict 3-second, single-connection compliance without any code changes.
- **Why `0.6s` Default Was Chosen for Production Runs:**
  1. **Dedicated Bulk Endpoint (`export.arxiv.org`):** Source archives are fetched exclusively from `https://export.arxiv.org/src/{id}v{n}` (fallback `https://export.arxiv.org/e-print/{id}v{n}`), arXiv's dedicated export mirror intended for automated harvesting, rather than the interactive web front-end or the Metadata Query API (`/api/query`).
  2. **Colab Runtime Budget at Corpus Scale:** Crawling 20,000 papers (~25,000–30,000+ version requests across multi-version submissions) with a strict 3-second finish-to-start sleep plus per-archive download latency (~0.5–1.5s) would require ~25–35+ hours of wall time, exceeding Google Colab session limits and amplifying disconnect overhead. Setting `DEFAULT_DELAY = 0.6s` caps the launch rate at **≤ 1.67 requests/second** globally, allowing full-corpus completion within practical Colab windows.
  3. **Concurrency Hides Latency Without Multiplying Request Rate:** Although `net_pool` allows up to 8 concurrent in-flight transfers (`DEFAULT_CONNECTIONS = 8`), every worker thread must pass through a single lock-protected gate (`_wait_rate_slot` with `_rate_lock`). Spacing is computed globally from the start of the previous request (`pacing = self.delay - (now - self._last_req_ts)`), meaning extra connections only overlap slow payload transfers of large archives rather than firing bursts of simultaneous requests.
- **Start-to-Start vs. Finish-to-Start Timing & Built-In Safeguards:**
  - Measuring spacing **start-to-start** provides predictable throughput across overlapping downloads, whereas sleeping **finish-to-start** is more conservative against transient rate limits. To prevent aggressive traffic under start-to-start `0.6s` pacing, `FastArxivClient` enforces four layers of protection:
    1. **Honest Identity & Connection Reuse:** Sends a fixed, non-rotated `User-Agent` containing a contact email (`HCMUS-IDS-M1-Downloader/3.0 (Academic Research) contact: ...`, extensible via `--contact-email`) over per-thread HTTP Keep-Alive sessions (`pool_maxsize=2`), avoiding TCP/TLS handshake storms.
    2. **Adaptive Throttle Cooldown & Dynamic Delay Backoff (`_note_throttle`):** On HTTP `429` or `403`, all threads immediately enter a shared cooldown of `max(min(25, 10 + 5 * attempt), Retry-After)` (honoring both integer-second and HTTP-date `Retry-After` headers, capped at `MAX_RETRY_AFTER_SEC = 300s`). When running in streaming mode (`download_stream`), HTTP `429` cooldowns are also propagated via `shared_cooldown` so upstream metadata calls pause together. Once per throttle burst (`if not already_cooling`), `self.delay` automatically increases by `1.25x` up to `max(MAX_ADAPTIVE_DELAY = 1.8s, 2 * base_delay)` without cascading across simultaneous in-flight workers.
    3. **Gradual Recovery (`_note_success`):** After **25 consecutive clean `200 OK` responses** (`_ok_streak >= 25`), `self.delay` relaxes by `0.8x` per streak, never dropping below `base_delay`.
    4. **HTTP 403 Circuit Breaker (`MAX_403_ATTEMPTS = 2`, `MAX_BLOCKED_STREAK = 5`):** Because HTTP `403` signals a potential server block rather than transient congestion, a version aborts after 2 `403` responses (`BlockedError`), and **5 consecutive blocked papers** immediately terminate the crawl (`exit_code = 3`, `reason = "blocked_by_server"`) after flushing checkpoints—guaranteeing the downloader never hammers arXiv if server limits tighten.
- **Empirical Behavior:** In full-corpus production runs on `export.arxiv.org`, this combination of `0.6s` global pacing, Keep-Alive reuse, adaptive backoff, and early PDF-only abort (`%PDF-` detection on the first 64 KiB) completed crawling without triggering sustained HTTP `429` throttling or IP bans.

---

#### 2.3. Selective Extraction Mechanism

All archives are inspected in RAM via `io.BytesIO` (`extractor.py`, `extract_tex_and_bib_from_bytes` and `_collect`):

- **Allowed & Conditional Extensions (`config.py`):**
  - **Always retained (`ALLOWED_EXTENSIONS`):** `.tex` and `.bib` files (case-insensitive).
  - **Purged in memory:** Figures/images (`.png`, `.jpg`, `.eps`, `.pdf`), build artifacts (`.aux`, `.log`, `.out`, `.toc`), macOS metadata (`__MACOSX`, `._*`), empty/whitespace-only files, and binary payloads disguised with text extensions (checked via `is_usable_text_member` for `\x00` bytes in the first 8 KiB and binary magic prefixes `%PDF-`, `%!PS`, `PK\x03\x04`, `\x89PNG`, `\xff\xd8\xff`, `GIF8`).
  - **Conditional `.bbl` retention (`CONDITIONAL_EXTENSIONS`):** Rather than unconditionally discarding `.bbl`, `.bbl` members are buffered in memory (`pending_bbl`) during archive scanning and written **only when** the version contains at least one `.tex` file, **zero `.bib` files**, and **no uncommented `\bibitem`** (`has_inline_bibitem` ignores `\bibitem` inside `%` comments). This preserves the sole bibliography source for downstream Milestone 2 reference extraction while keeping disk usage minimal.
- **Size & Memory Safety Caps:**
  - Raw download cap: `MAX_ARCHIVE_BYTES = 500 MiB` (checked via `Content-Length` and streaming byte count; raises non-retryable `ArchiveTooLarge`).
  - Single kept member cap: `MAX_MEMBER_BYTES = 100 MiB`; per-version uncompressed/kept cap: `MAX_UNCOMPRESSED_BYTES = 500 MiB`. Oversize text members are skipped and logged in `skipped_oversize_files` with `partial: true`.
- **Path Sanitization & Collision Prevention:**
  - `sanitize_relative_path()` blocks path traversal (`..`), strips leading slashes, drops macOS resource forks, and replaces Windows-forbidden characters (`<>:"|?*` and ASCII `< 32`) with `_`.
  - `_unique_rel()` prevents silent case-insensitive overwrites (e.g., `Fig.tex` vs `fig.tex` on Windows/macOS) by appending `__dup1`, `__dup2` and recording the `original -> stored` mapping in `renamed_files` for the downstream LaTeX parser.
- **Atomic Cleanup on Failure:** Any exception during extraction (including disk write errors wrapped as `ExtractWriteError`) triggers `_cleanup()`, deleting all partially written files and newly created empty subdirectories for that version.

---

#### 2.4. Handling Divergent Source Packaging Types

`extract_tex_and_bib_from_bytes()` dispatches based on magic bytes and structural probing in strict priority order:

| Packaging Type | Detection Mechanism | Handling & Logged `source_type` |
| :--- | :--- | :--- |
| **HTTP 404** | Matches `_NOT_FOUND_PAYLOAD` | Skips extraction; `status = "no_tex_source"`, `source_type = "not_found_404"`. |
| **PDF-only Submission** | First 64 KiB chunk starts with `b"%PDF-"` | **Early-aborted in `_read_body()`** without downloading the rest of the PDF; `status = "no_tex_source"`, `source_type = "pdf_only"`. |
| **ZIP Archive (`.zip`)** | Magic bytes `b"PK\x03\x04"` | Unpacked in RAM via `zipfile.ZipFile`; `source_type = "zip"` (or `"zip_without_tex"`, `"corrupt_zip"`, `"unsupported_zip"`). |
| **Standard Tarball (`.tar` / `.tar.gz`)** | Gzip magic `b"\x1f\x8b"` decompressed via `_bounded_gunzip` (`zlib`, `wbits=31`, verifying `d.eof`), then `tarfile.open(..., mode="r:*")` | Unpacks multi-file LaTeX projects in RAM; `source_type = "tar"` (or `"tar_without_tex"`, `"corrupt_tar"`, `"corrupt_gzip"`). |
| **Oversize Figure-Heavy `.tar.gz` (> 500 MiB uncompressed)** | `_bounded_gunzip` hits `MAX_UNCOMPRESSED_BYTES` | **Streamed-tar fallback (`_extract_tar_stream`, `mode="r|gz"`):** reads members sequentially up to `MAX_TAR_TOTAL_BYTES = 4 GiB`, extracting `.tex`/`.bib` without holding the full decompressed archive in RAM (`source_type = "tar"`, or `"gzip_too_large"` on failure). |
| **Single Plain or Gzipped `.tex` / `.bib` (`.gz`)** | Non-tar payload inspected by `classify_plain_source()` on the first 64 KiB for LaTeX (`\documentclass`, `\begin{`, `\section`, ...) or BibTeX (`@article`, `@inproceedings`, ...) markers, rejecting HTML/binaries | Saved as `main.tex` or `refs.bib`; `source_type = "single_tex"` or `"single_bib"`, with `renamed_files = {"(single-file source)": fname}`. |
| **Other / Unusable** | Fails all checks above | `status = "no_tex_source"`, `source_type = "pdf_or_other"`. |

---

#### 2.5. Execution Audit Logging: `download_status.json` & `download_summary.json`

Instead of a single flat manifest, execution metadata is split into two atomically persisted JSON files (`tmp` + `os.replace`) under `data/output/papers_download_meta/`:

1. **Per-Paper / Per-Version State (`download_status.json`, `SCHEMA_VERSION = 2`):**
   Updated every `CHECKPOINT_EVERY = 20` completed publications, after each audit batch, and on shutdown (`SIGINT`/`SIGTERM`). Each `arxiv_id` entry stores:
   - Paper-level fields: `arxiv_id`, `schema_version`, `paper_status` (`"success"`, `"no_tex_source"`, `"error"`), `versions_expected`, `total_raw_archive_bytes`, `total_uncompressed_bytes`, `total_kept_tex_bib_bytes`, `download_time_sec`.
   - Per-version dictionary `version_downloads[vN]`: `version_id`, `status`, `source_type`, `raw_archive_bytes`, `uncompressed_total_bytes`, `kept_tex_bib_bytes`, `tex_file_count`, `bib_file_count`, `bbl_file_count`, `kept_files`, plus optional `skipped_oversize_files`, `partial`, `renamed_files`, `attempts`, and `error`.
2. **Corpus-Wide Summary (`download_summary.json` / `download_summary_limit.json`, `stats.py`):**
   - Run metadata and cumulative timing across resumed runs: `run_state`, `exit_code`, `reason`, `previous_wall_time_sec`, `session_wall_time_sec`, `total_wall_time_sec`, `avg_wall_time_per_paper_sec`.
   - OS-level peak memory (`peak_rss_mb` via `resource.getrusage` on POSIX or `psutil` `peak_wset` on Windows, capturing native `zlib`/`tarfile` buffers beyond the Python heap).
   - `storage_metrics`: `total_versions`, `versions_by_source_type`, `versions_not_found_404`, `versions_partial_oversize`, `versions_with_renamed_files`, `versions_failed_permanently`, `total_tex_files`, `total_bib_files`, `total_bbl_files`, `total_kept_files` (`tex + bib + bbl`), `total_raw_archive_bytes`, `total_uncompressed_bytes`, `total_kept_tex_bib_bytes`, `total_saved_bytes_vs_uncompressed`, `storage_reduction_ratio_vs_uncompressed_pct`, and `storage_reduction_ratio_vs_raw_archive_pct`.

---

#### 2.6. Distinctive Engineering Highlights

- **Immediate RAM Release from `Future` Objects (`holder.pop()`):** `fetch_single_version_task()` wraps raw archive bytes in a single-element list `[data]`. As soon as `extract_paper_to_existing_folders()` retrieves the future, it executes `raw_b = holder.pop()` and deletes `raw_b` in `finally`, preventing completed `Future` instances from pinning tens or hundreds of megabytes in RAM.
- **PDF-Only Early Abort:** Detecting `b"%PDF-"` on the very first 64 KiB chunk avoids downloading multi-megabyte PDF files over the network.
- **Streamed-Tar Fallback for Figure-Heavy Papers:** Papers whose compressed `.tar.gz` expands past 500 MiB (typically high-resolution figures) are still successfully extracted via streaming `tarfile` (`r|gz`) instead of failing or causing OOM crashes.
- **Conditional `.bbl` Preservation:** Automatically rescues compiled bibliographies when neither `.bib` nor inline `\bibitem` exists in `.tex`, directly improving Milestone 2 reference coverage without bloating disk usage.
- **Corrupt Checkpoint Protection:** `_load_status()` renames unreadable checkpoint files to `.corrupt-<timestamp>` rather than silently overwriting previous crawl progress; permanent archive failures (`PERMANENT_ERROR_TYPES`) stop retrying after 3 attempts while transient network/HTTP errors remain retryable indefinitely.
- **Windows-Safe Interruption (`interruptible_result`):** Polls `fut.result(timeout=1.0)` in a loop so `Ctrl+C` remains immediately responsive on Windows, draining finished work and flushing checkpoints cleanly.

---

#### 2.7. Strengths & Limitations

##### Strengths
- **Extreme Storage Efficiency:** In-memory filtering typically cuts disk footprint by **>95%** compared to uncompressed arXiv archives while keeping `.tex`, `.bib`, and necessary `.bbl` files intact.
- **High Resilience & Resumability:** Per-version resume, atomic checkpointing, post-crawl audit recovery, adaptive rate-limit backoff, and HTTP 403 circuit breakers allow multi-hour crawls on Google Colab or local machines to survive disconnects and restarts without data loss.
- **Unified Batch & Streaming Architecture:** Both standalone CLI runs (`download_corpus`) and concurrent Milestone 1 pipeline runs (`download_stream`) share one `_engine`, preventing behavior drift.
- **Strong Safety Guarantees:** Path traversal defense, case-insensitive collision tracking (`renamed_files`), gzip truncation verification (`d.eof`), and atomic rollback on extraction errors protect downstream parsers from malformed layouts.

##### Limitations
- **Default Pacing vs. Conservative 3s Baseline:** `DEFAULT_DELAY = 0.6s` (start-to-start) is tuned for practical Colab runtimes on `export.arxiv.org` and relies on adaptive backoff + the 403 circuit breaker if server policies tighten; runs that require strict compliance with the 3-second single-connection guideline should explicitly pass `--delay 3 --connections 1`.
- **Whole-Snapshot Checkpoint Overhead:** `_save_status()` serializes and atomically replaces the entire `download_status.json` dictionary every 20 papers; at tens of thousands of publications this JSON write becomes progressively heavier than an append-only log (e.g., JSONL/SQLite).
- **Single-Process Multi-Threading (GIL):** Archive decompression (`zlib`/`tarfile` release the GIL for C work, but Python-level scanning still shares one process) and `extract_time_sec` is not tracked separately from `download_time_sec` (which sums per-version fetch latency including rate-limit waits).
- **No Pre-Existing Folder Auto-Creation in Main Pass:** `_require_prepared_folder()` strictly requires Module 1 (`entry_discovery`) to have created `papers/<YYMM-NNNNN>/<vN>/` beforehand (only `audit.py` calls `mkdir` during recovery).
- **Hard 500 MiB Raw Archive Ceiling & Unexpanded Macros in `\bibitem` Check:** Raw archives exceeding `MAX_ARCHIVE_BYTES = 500 MiB` are skipped (`ArchiveTooLarge`), and `has_inline_bibitem()` uses a line-level regex without macro expansion, so an indirect `\bibitem` inside a custom macro could cause a `.bbl` to be kept unnecessarily (a safe false positive rather than data loss).
- **New-Style arXiv IDs Only:** `index.py` explicitly rejects pre-2007 slash-based IDs (e.g., `hep-th/9901001`) by design to keep folder hierarchies flat.
