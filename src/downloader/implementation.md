# Full-Text Source Downloader (`src/downloader`) — Highlights

Fetches raw LaTeX source archives for every `(paper, version)` pair discovered in Milestone 1, inspects and unpacks them **entirely in RAM**, and writes only `.tex`, `.bib`, and conditionally required `.bbl` files to disk.

> For the full architectural walkthrough (rate-limiting mechanics, packaging dispatch table, audit schemas, and trade-offs), see [implementation.ipynb](implementation.ipynb).

## Module Map

| File | Responsibility |
| :--- | :--- |
| `cli.py` / `__main__.py` | CLI flags (`--delay`, `--connections`, `--workers`, `--limit`, `--skip-audit`). |
| `runner.py` / `pipeline.py` | Unified batch (`download_corpus`) & live streaming (`download_stream`) engine with bounded sliding-window backpressure and atomic checkpoints. |
| `client.py` | Thread-safe `FastArxivClient`: per-thread Keep-Alive sessions, global rate gate, adaptive `429`/`403` cooldown, and 403 circuit breaker. |
| `extractor.py` | In-memory inspection & selective extraction (`.tex`, `.bib`, conditional `.bbl`), streamed-tar fallback, path sanitization, and collision tracking. |
| `audit.py` | Post-crawl verification and batched recovery of missing/retryable versions. |
| `stats.py` / `config.py` / `index.py` / `utils.py` | Storage reduction & peak-RSS reporting, constants, index validation, and atomic JSON helpers. |

## Key Engineering Highlights

- **>95% Disk Footprint Reduction:** Binary figures, PDFs, build artifacts, and disguised binary files are filtered out in RAM before touching disk.
- **Conditional `.bbl` Preservation:** `.bbl` files are buffered and persisted **only** when a version has `.tex` files, zero `.bib` files, and no uncommented inline `\bibitem` — preserving bibliography coverage for Milestone 2 without bloating storage.
- **Early PDF-Only Abort & Streamed-Tar Fallback:** Stops downloading `%PDF-` submissions after the first 64 KiB chunk, and switches figure-heavy `.tar.gz` archives (>500 MiB uncompressed) to streaming `tarfile` (`r|gz`, up to 4 GiB) to prevent OOM crashes.
- **Immediate `Future` RAM Release (`holder.pop()`):** Raw archive bytes are popped out of completed futures immediately upon extraction so finished tasks never pin megabytes of RAM.
- **Configurable Polite Rate Limiting (`export.arxiv.org`):** All worker threads share a single global pacing gate (`--delay`, default `0.6s` on `export.arxiv.org`; pass `--delay 3 --connections 1` for strict 3s single-connection etiquette), paired with `Retry-After`-aware adaptive backoff (`1.25x` up, `0.8x` recovery after 25 clean calls) and a 5-paper HTTP `403` circuit breaker.
- **Crash-Safe Resume & Post-Crawl Audit:** Atomic checkpoints every 20 papers (`download_status.json`), corrupt-checkpoint preservation, Windows-safe `Ctrl+C` draining, and an automatic post-crawl audit pass (`audit.py`).

## Quick Usage

```bash
# Default run (export.arxiv.org, 0.6s global pacing + adaptive backoff)
python -m src.downloader --index data/input/papers_index.json --output data/output

# Strict 3-second, single-connection etiquette mode
python -m src.downloader --delay 3 --connections 1
```
