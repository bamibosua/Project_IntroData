"""Run Milestone 2 in parallel over the publications that already exist on disk.

Every publication is one job for a pool of worker processes. A worker runs the four stages for its
publication (PARSE -> CLEANUP -> DEDUP_REF -> DEDUP_FULLTEXT), so all CPU cores stay busy.

* Heaviest publications are scheduled first and results are taken as soon as they are ready
  (`wait(FIRST_COMPLETED)`), so one huge bibliography cannot block the other workers.
* The result tables are nevertheless written in **sorted publication order**: finished publications are
  appended to a spool (`dedup_fulltext/_spool`) and copied in sorted order when the run completes. The row
  order inside each publication (which carries the sibling order of `hierarchy`) is never changed.
* The spool is also the checkpoint: running the same command again skips publications that are already in it
  (`--restart` discards it).

Inputs : data/milestone1/papers/<pub>/vN/...        (Milestone 1)
Outputs: data/milestone2/parsed_structure/<pub>/vN/{outline.json,merged.tex}
         data/milestone2/cleaned_structure/<pub>/vN/cleaned_nodes.json
         data/milestone2/reference_output/papers_with_ref|papers_without_ref/.../<pub>/{references.bib,cite_map.json}
         data/milestone2/reference_output/{bibtex.jsonl,reference_statistics.json}
         data/milestone2/meta/reference_reports/ (diagnostics used by --manual-only)
         data/milestone2/dedup_fulltext/{elements,hierarchy,coverage}.jsonl, dedup_summary.json
         data/milestone2/meta/benchmarks/m2_benchmark_*.json, data/milestone2/meta/logs/<stage>_errors.jsonl

Usage: python run_m2.py [--papers-dir PATH] [--reference-output PATH] [--workers 2] [--limit N] [--paper-id ID]
"""

from __future__ import annotations

import argparse
from collections import Counter, deque
import contextlib
import io
import json
import logging
import multiprocessing
import os
from pathlib import Path
import queue
import shutil
import sys
import threading
import time

SRC = Path(__file__).resolve().parent
ROOT = SRC.parent
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import m2_benchmark as benchmark  # noqa: E402

logger = logging.getLogger("run_m2")
STAGE_NAMES = ("PARSE", "CLEANUP", "DEDUP_REF", "DEDUP_FULLTEXT")

DATA_M1 = ROOT / "data" / "milestone1"
DATA_M2 = ROOT / "data" / "milestone2"
PAPERS = DATA_M1 / "papers"
PARSED = DATA_M2 / "parsed_structure"
CLEANED = DATA_M2 / "cleaned_structure"
REFERENCES = DATA_M2 / "reference_output"
DEDUP = DATA_M2 / "dedup_fulltext"
SPOOL = DEDUP / "_spool"
WORK = DATA_M2 / "meta" / "work"
LOGS = DATA_M2 / "meta" / "logs"  # <stage>_errors.jsonl, one file per stage
PROGRESS_EVERY = 50
PROGRESS_INTERVAL_SEC = 15.0
HEARTBEAT_INTERVAL_SEC = 30.0
MAX_CONSOLE_ERRORS_PER_CODE = 5
DEFAULT_PUB_TIMEOUT_SEC = 180.0
SPOOL_FLUSH_EVERY = 20
TABLES = ("elements", "hierarchy", "coverage", "bibtex", "reference_errors")


def _version_number(path: Path) -> int:
    return int(path.name[1:])


def _publish(source: Path, destination: Path) -> None:
    """Replace destination with source (one publication directory)."""
    if destination.exists():
        shutil.rmtree(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(destination))


_EVENTS = None  # multiprocessing queue shared with the parent, set in each worker
_WORKER_CTX: dict | None = None


def _get_worker_ctx() -> dict:
    """Import stage modules and compute parser code signature once per worker process."""
    global _WORKER_CTX
    if _WORKER_CTX is None:
        from parsing.runner import _code_signature, parse_publication_fast
        from cleanup_normalize import cleanup_leaves
        from dedup_fulltext.engine import deduplicate_publication
        from reference_pipeline.main import process_single_paper
        from reference_pipeline.exporting.reference_output_layout import paper_output_paths

        _WORKER_CTX = {
            "parse_publication_fast": parse_publication_fast,
            "code_signature": _code_signature(),
            "cleanup_leaves": cleanup_leaves,
            "deduplicate_publication": deduplicate_publication,
            "process_single_paper": process_single_paper,
            "paper_output_paths": paper_output_paths,
        }
    return _WORKER_CTX


def _init_worker(events) -> None:
    global _EVENTS
    _EVENTS = events
    _get_worker_ctx()


def _worker_loop(task_q, result_q, events, papers: str, directories: dict, compact: bool) -> None:
    """Persistent worker process: signals readiness after init, then handles publications until None."""
    try:
        _init_worker(events)
    except Exception as exc:
        result_q.put(("init_error", f"{type(exc).__name__}: {exc}"))
        return
    result_q.put(("ready", None))
    while True:
        pid = task_q.get()
        if pid is None:
            return
        outcome = process_publication(pid, papers, directories, compact)
        result_q.put(("outcome", outcome))


def _emit(*event) -> None:
    if _EVENTS is not None:
        _EVENTS.put(event)


def _quiet(function, *args, **kwargs):
    """Call a stage that prints progress and discard its output (many workers run at once)."""
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return function(*args, **kwargs)


# ------------------------------------------------------------------------------------------ worker


def _format_dedup_issue(item: dict) -> str:
    """Format a dedup_issues item as a concise single-line English message."""
    code = str(item.get("code") or "DEDUP_ISSUE")
    if code in ("CITE_KEY_CONFLICT_IN_VERSION", "CITE_KEY_CONFLICT_ACROSS_VERSIONS"):
        return f"key={item.get('key')} ({len(item.get('targets') or [])} targets)"
    if code == "MERGED_METADATA_CONFLICT":
        return f"key={item.get('key')} field={item.get('field')} (matched_on={item.get('matched_on')})"
    if code == "BIBTEX_KEY_CASE_COLLISION":
        return f"{len(item.get('targets') or [])} keys differing only by case"
    if code == "IDENTIFIER_REPEATED_AFTER_DEDUP":
        return f"{item.get('field')}={item.get('value')} ({len(item.get('targets') or [])} targets)"
    parts = [
        f"{k}={v}"
        for k, v in item.items()
        if k not in ("level", "code") and isinstance(v, (str, int, float))
    ]
    text = ", ".join(parts) if parts else "see m2_logs for details"
    return text if len(text) <= 120 else text[:117] + "..."


def process_publication(pid: str, papers: str, directories: dict, compact: bool = True) -> dict:
    """Worker: all four stages for one publication via in-memory handoff. Returns small picklable results."""
    ctx = _get_worker_ctx()
    parse_publication_fast = ctx["parse_publication_fast"]
    code_signature = ctx["code_signature"]
    cleanup_leaves = ctx["cleanup_leaves"]
    deduplicate_publication = ctx["deduplicate_publication"]
    process_single_paper = ctx["process_single_paper"]
    paper_output_paths = ctx["paper_output_paths"]

    started = time.perf_counter()
    stages: dict[str, float] = {}
    outcome = {"publication": pid, "status": "ok", "versions": 0, "parse": {}, "cleanup": {},
               "references": {}, "reference_paper": None, "reference_errors": b"",
               "result": None, "cite_map": {}, "bibtex": "", "error": None, "issues": []}
    stage = "PARSE"
    nodes_pair = (0, 0)

    def issue(stage_name, version, level, code, message, details=None):
        item = {
            "stage": stage_name,
            "publication": pid,
            "version": version,
            "level": level,
            "code": code,
            "message": message,
        }
        if details is not None:
            item["details"] = details
        outcome["issues"].append(item)
        _emit("issue", item)  # shown immediately, not when the whole publication ends

    work = Path(directories["work"]) / f"{pid}_{os.getpid()}"
    parsed, cleaned, ref_work = work / "parsed", work / "cleaned", work / "references"
    try:
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)

        # 1. Multi-file gathering + hierarchy outline (parsing).
        stage = "PARSE"
        _emit("stage", stage, pid)
        t = time.perf_counter()
        parse_res = _quiet(parse_publication_fast, Path(papers), parsed, pid, code_signature=code_signature)
        stages["parse"] = time.perf_counter() - t
        outcome["parse"] = parse_res.get("status_counts", {})
        outcome["versions"] = parse_res.get("versions_seen", 0)
        pub_parsed = parsed / pid
        parsed_versions = parse_res.get("versions", [])
        for ver_info in parsed_versions:
            record = ver_info["outline"]
            if record.get("status") in ("partial", "failed"):
                codes = sorted({d.get("code", "?") for d in record.get("diagnostics", [])
                                if d.get("affects_completeness")}) or ["no completeness diagnostics"]
                issue("PARSE", ver_info["version"],
                      "error" if record["status"] == "failed" else "warning",
                      f"PARSE_{record['status'].upper()}",
                      record["status"] + " (" + ", ".join(codes) + ")")

        # 2. Cleanup / normalization into leaf nodes (in-memory handoff from PARSE).
        stage = "CLEANUP"
        _emit("stage", stage, pid)
        t = time.perf_counter()
        docs = []
        cleanup_ok = cleanup_failed = 0
        for ver_info in parsed_versions:
            ver_num = ver_info["version"]
            outline = ver_info["outline"]
            if outline.get("status") == "failed":
                cleanup_failed += 1
                continue  # already reported by the PARSE stage
            try:
                cleaned_doc = _quiet(cleanup_leaves.transform, ver_info["merged_text"], outline)
                out_file = cleaned / pid / f"v{ver_num}" / "cleaned_nodes.json"
                out_file.parent.mkdir(parents=True, exist_ok=True)
                out_file.write_bytes(json.dumps(cleaned_doc, ensure_ascii=False, indent=2).encode("utf-8"))
                cleaned_doc["version"] = ver_num
                docs.append(cleaned_doc)
                cleanup_ok += 1
            except (ValueError, TypeError, KeyError, FileNotFoundError, OSError) as exc:
                cleanup_failed += 1
                issue("CLEANUP", ver_num, "error", "CLEANUP_FAILED", str(exc))
        if parsed_versions:
            outcome["cleanup"] = {"successful_or_empty": cleanup_ok, "failed": cleanup_failed}
        stages["cleanup"] = time.perf_counter() - t

        # 3. Reference extraction + cross-version reference deduplication (reference_pipeline).
        stage = "DEDUP_REF"
        _emit("stage", stage, pid)
        t = time.perf_counter()
        cite_map: dict[str, str] = {}
        folders: list[Path] = []
        if pub_parsed.is_dir():
            ref_res = _quiet(process_single_paper, pub_parsed, ref_work, papers_dir=Path(papers))
            paper = ref_res["paper_report"]
            outcome["reference_paper"] = paper
            outcome["reference_errors"] = ref_res["reference_errors"]
            for version, info in paper.get("versions", {}).items():
                code = info.get("reference_issue")
                try:
                    number = int(version.lstrip("v"))
                except ValueError:
                    number = None
                if code in ("REFERENCE_PARSE_FAILED", "REFERENCE_SOURCE_READ_ERROR"):
                    checks = ", ".join(f"{k}={v}" for k, v in info.get("source_checks", {}).items())
                    issue("DEDUP_REF", number, "error", code, checks)
                for message in info.get("errors", []):
                    issue("DEDUP_REF", number, "warning", "REF_SOURCE_WARNING", str(message))
            conflict_keys: set[str] = set()
            for item in paper.get("dedup_issues", []):
                item_code = str(item.get("code") or "DEDUP_ISSUE")
                if item_code in ("CITE_KEY_CONFLICT_IN_VERSION", "CITE_KEY_CONFLICT_ACROSS_VERSIONS") and item.get("key"):
                    conflict_keys.add(str(item["key"]))
                level = "error" if str(item.get("level", "")).lower() in ("error", "critical") else "warning"
                details = {k: v for k, v in item.items() if k not in ("level", "code")}
                issue("DEDUP_REF", None, level, item_code, _format_dedup_issue(item), details=details)
            ambiguous = paper.get("ambiguous_citation_keys") or {}
            extra_ambiguous = {k: v for k, v in ambiguous.items() if k not in conflict_keys}
            if extra_ambiguous:
                issue("DEDUP_REF", None, "warning", "AMBIGUOUS_CITATION_KEYS",
                      f"{len(extra_ambiguous)} key(s) reused across versions",
                      details=extra_ambiguous)
            outcome["references"] = {
                "raw": paper.get("raw_references", 0),
                "unique": paper.get("unique_references", 0),
                "bib_entries_seen": paper.get("bib_entries_seen", 0),
                "bib_entries_skipped_uncited": paper.get("bib_entries_skipped_uncited", 0),
            }
            outcome["bibtex"] = ref_res["bibtex"]
            cite_map = ref_res["cite_map"]
            folders = [ref_res["paper_output"]]
        outcome["cite_map"] = cite_map
        stages["dedup_ref"] = time.perf_counter() - t

        # 4. Full-text deduplication across the versions of this publication (in-memory handoff).
        stage = "DEDUP_FULLTEXT"
        _emit("stage", stage, pid)
        t = time.perf_counter()
        if docs:
            outcome["result"] = deduplicate_publication(
                pid, docs, cite_key_map=cite_map or None, compact_containers=compact)
            stats = outcome["result"]["stats"]
            nodes_pair = (stats["nodes_before"], stats["nodes_after"])
            for field, code, text in (
                ("orphan_edges", "ORPHAN_EDGES", "edges skipped (parent missing)"),
                ("leaf_mismatch_versions", "LEAF_MISMATCH", "versions whose leaf count differs from cleanup"),
                ("duplicate_versions", "DUPLICATE_VERSIONS", "duplicate version documents skipped"),
            ):
                if stats.get(field):
                    issue("DEDUP_FULLTEXT", None, "warning", code, f"{stats[field]} {text}")
        stages["dedup_fulltext"] = time.perf_counter() - t

        # Publish references and their companion artifacts only after all stages succeed.
        if folders:
            references_root = Path(directories["references"])
            for old in paper_output_paths(references_root, pid):
                if not old.is_relative_to(references_root) or old.resolve() != old:
                    raise ValueError(f"Invalid reference output location: {old}")
            for old in paper_output_paths(references_root, pid):
                if old.is_dir():
                    shutil.rmtree(old)
            for folder in folders:
                _publish(folder, references_root / folder.relative_to(ref_work))
        if pub_parsed.exists():
            _publish(pub_parsed, Path(directories["parsed"]) / pid)
        if (cleaned / pid).exists():
            _publish(cleaned / pid, Path(directories["cleaned"]) / pid)
        if not docs:
            outcome["status"] = "empty"
    except Exception as exc:  # one broken publication must not stop the corpus
        outcome["status"] = "failed"
        outcome["error"] = f"{type(exc).__name__}: {exc}"
        issue(stage, None, "error", "STAGE_ABORTED", outcome["error"])
    finally:
        shutil.rmtree(work, ignore_errors=True)
        refs_meta = outcome["references"]
        _emit("pub_done", pid, {
            "status": outcome["status"],
            "refs_raw": refs_meta.get("raw", 0),
            "refs_unique": refs_meta.get("unique", 0),
            "bib_skipped": refs_meta.get("bib_entries_skipped_uncited", 0),
            "nodes_before": nodes_pair[0],
            "nodes_after": nodes_pair[1],
        })
    outcome["stages"] = stages
    outcome["elapsed"] = time.perf_counter() - started
    return outcome


# ------------------------------------------------------------------------------- progress (parent)


def _watch(
    events,
    total,
    started,
    issue_counts,
    issue_code_counts,
    issue_publications,
    issue_files,
) -> None:
    """Parent thread: write full JSONL issue logs, print concise errors, and emit unified progress/heartbeat."""
    done = 0
    pub_counts = {"ok": 0, "empty": 0, "failed": 0}
    refs_raw = refs_unique = bib_skipped = 0
    nodes_before = nodes_after = 0
    active: dict[str, tuple[str, float]] = {}
    console_error_counts: Counter[tuple[str, str]] = Counter()
    last_report_time = started
    last_reported_done = 0

    def emit_progress(now: float) -> None:
        nonlocal last_report_time, last_reported_done
        elapsed = now - started
        rate = done / elapsed if elapsed else 0.0
        eta = (total - done) / rate if rate else 0.0
        pct = (100.0 * done / total) if total else 100.0
        total_errs = sum(c["error"] for c in issue_counts.values())
        total_warns = sum(c["warning"] for c in issue_counts.values())
        logger.info(
            "[M2] %d/%d pubs (%.1f%%) | ok=%d empty=%d fail=%d | "
            "refs %s->%s (skipped %s uncited) | nodes %s->%s | err=%d warn=%d | %.1f pub/s, ETA %.0fs",
            done, total, pct, pub_counts["ok"], pub_counts["empty"], pub_counts["failed"],
            f"{refs_raw:,}", f"{refs_unique:,}", f"{bib_skipped:,}",
            f"{nodes_before:,}", f"{nodes_after:,}", total_errs, total_warns, rate, eta,
        )
        last_report_time = now
        last_reported_done = done

    while True:
        try:
            event = events.get(timeout=5.0)
        except queue.Empty:
            now = time.perf_counter()
            if active and (now - last_report_time) >= HEARTBEAT_INTERVAL_SEC:
                sample = sorted(active.items(), key=lambda kv: kv[1][1])[:4]
                parts = [f"{pid} [{stg} {now - ts:.0f}s]" for pid, (stg, ts) in sample]
                suffix = f" (+{len(active) - 4} more)" if len(active) > 4 else ""
                logger.info("[M2] Active (%d/%d done): %s%s", done, total, ", ".join(parts), suffix)
                last_report_time = now
            continue

        if event is None:
            return

        kind = event[0]
        if kind == "issue":
            item = event[1]
            stage_name = item["stage"] or active.get(item["publication"], ("PARSE", 0))[0]
            item["stage"] = stage_name
            level = item["level"]
            code = str(item.get("code") or "ISSUE")
            issue_counts[stage_name][level] += 1
            issue_code_counts[stage_name][code] += 1
            issue_publications[stage_name].add(item["publication"])
            issue_files[stage_name].write(json.dumps(item, ensure_ascii=False) + "\n")
            issue_files[stage_name].flush()
            if level == "error":
                key = (stage_name, code)
                console_error_counts[key] += 1
                seen_err = console_error_counts[key]
                where = item["publication"] + (f" v{item['version']}" if item["version"] else "")
                if seen_err <= MAX_CONSOLE_ERRORS_PER_CODE:
                    logger.error("[%s] ERROR %s: %s - %s", stage_name, where, code, item["message"])
                elif seen_err == MAX_CONSOLE_ERRORS_PER_CODE + 1:
                    logger.error("[%s] Further %s errors suppressed on console (see %s).",
                                 stage_name, code, issue_files[stage_name].name)
        elif kind == "stage":
            _, stage_name, pid = event
            active[pid] = (stage_name, time.perf_counter())
        elif kind == "pub_done":
            _, pid, stats = event
            active.pop(pid, None)
            done += 1
            status = stats.get("status", "ok")
            pub_counts[status] = pub_counts.get(status, 0) + 1
            refs_raw += stats.get("refs_raw", 0)
            refs_unique += stats.get("refs_unique", 0)
            bib_skipped += stats.get("bib_skipped", 0)
            nodes_before += stats.get("nodes_before", 0)
            nodes_after += stats.get("nodes_after", 0)
            now = time.perf_counter()
            if (
                done % PROGRESS_EVERY == 0
                or done == total
                or ((now - last_report_time) >= PROGRESS_INTERVAL_SEC and done > last_reported_done)
            ):
                emit_progress(now)


# --------------------------------------------------------------------- spool: checkpoint + ordering


class _Spool:
    """Append-only store of finished publications: raw bytes per table plus an index of (offset, length).

    Used as the resume checkpoint, and to write the final tables in sorted publication order even though
    publications finish in any order.
    """

    def __init__(self, directory: Path, restart: bool) -> None:
        self.dir = directory
        if restart:
            shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True, exist_ok=True)
        self.index: dict[str, dict] = {}
        self.size = {t: (directory / f"{t}.bin").stat().st_size if (directory / f"{t}.bin").exists() else 0
                     for t in TABLES}
        index_path = directory / "index.jsonl"
        if index_path.exists():
            for line in index_path.read_text(encoding="utf-8").splitlines():
                try:
                    record = json.loads(line)
                except ValueError:
                    break  # a half-written last line
                if all(off + length <= self.size[t] for t, (off, length) in record["offsets"].items()):
                    self.index[record["key"]] = record
                else:
                    break
        # Drop bytes of a publication whose index line was never written.
        for t in TABLES:
            end = max((off + length for r in self.index.values() for tt, (off, length) in r["offsets"].items()
                       if tt == t), default=0)
            if end < self.size[t]:
                with (directory / f"{t}.bin").open("r+b") as handle:
                    handle.truncate(end)
                self.size[t] = end
        with index_path.open("w", encoding="utf-8") as handle:  # rewrite only the valid records
            for record in self.index.values():
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.files = {t: (directory / f"{t}.bin").open("ab") for t in TABLES}
        self.index_file = index_path.open("a", encoding="utf-8")
        self._pending_flushes = 0

    def flush(self) -> None:
        for handle in (*self.files.values(), self.index_file):
            handle.flush()
        self._pending_flushes = 0

    def add(self, key: str, chunks: dict[str, bytes], meta: dict) -> None:
        offsets = {}
        for table in TABLES:
            data = chunks.get(table, b"")
            offsets[table] = [self.size[table], len(data)]
            if data:
                self.files[table].write(data)
                self.size[table] += len(data)
        record = {"key": key, "offsets": offsets, **meta}
        self.index[key] = record
        self.index_file.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._pending_flushes += 1
        if self._pending_flushes >= SPOOL_FLUSH_EVERY:
            self.flush()

    def assemble(self, keys: list[str], table: str, destination: Path) -> None:
        """Copy the rows of `keys` (already sorted) into `destination`, atomically."""
        self.flush()
        tmp = destination.with_name(destination.name + ".tmp")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tmp.open("wb") as out, (self.dir / f"{table}.bin").open("rb") as source:
            for key in keys:
                offset, length = self.index[key]["offsets"].get(table, (0, 0))
                if not length:
                    continue
                source.seek(offset)
                remaining = length
                while remaining:
                    block = source.read(min(remaining, 1 << 20))
                    if not block:
                        raise OSError(f"Spool truncated while reading {key}")
                    out.write(block)
                    remaining -= len(block)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, destination)

    def close(self) -> None:
        for handle in (*self.files.values(), self.index_file):
            handle.close()


def _rows(rows: list[dict]) -> bytes:
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8")


def _publication_weight(path: Path) -> int:
    """Total bytes below a publication folder: the bigger the source, the earlier it is scheduled."""
    total, stack = 0, [path]
    while stack:
        try:
            with os.scandir(stack.pop()) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
                    else:
                        try:
                            total += entry.stat(follow_symlinks=False).st_size
                        except OSError:
                            pass
        except OSError:
            pass
    return total


# ----------------------------------------------------------------------------------------- main


def _select(args, papers: Path) -> list[str]:
    if not papers.is_dir():
        raise SystemExit(f"Input directory does not exist: {papers}")
    names = sorted(p.name for p in papers.iterdir() if p.is_dir())
    if args.paper_id:
        names = [n for n in names if n == args.paper_id]
    return names[: args.limit] if args.limit else names


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Run Milestone 2 in parallel per publication.")
    parser.add_argument("--papers-dir", type=Path, help="input folder with downloaded paper sources")
    parser.add_argument("--reference-output", type=Path, default=REFERENCES, help="reference export directory")
    parser.add_argument("--workers", type=int, default=2, help="worker processes (default: 2, the Colab CPU)")
    parser.add_argument("--limit", type=int, help="only the first N publications (tables go to dedup_fulltext/limit_N)")
    parser.add_argument("--paper-id", help="only this publication directory name")
    parser.add_argument("--restart", action="store_true", help="discard the spool and process everything again")
    parser.add_argument("--no-heavy-first", action="store_true", help="keep alphabetical submission order")
    parser.add_argument("--keep-container-text", action="store_true",
                        help="store full text in paragraphs/lists/items as well")
    parser.add_argument("--keep-spool", action="store_true",
                        help="keep _spool directory after assembling final tables")
    parser.add_argument("--pub-timeout", type=float, default=DEFAULT_PUB_TIMEOUT_SEC,
                        help=f"per-publication timeout in seconds (default: {int(DEFAULT_PUB_TIMEOUT_SEC)}; 0 disables)")
    return parser.parse_args(argv)


def _run_worker_pool(
    todo: list[str],
    workers: int,
    papers: str,
    directories: dict,
    compact: bool,
    events,
    pub_timeout: float,
    record_fn,
) -> None:
    """Run `todo` across `workers` processes, killing and respawning any worker that exceeds `pub_timeout`."""
    pending = deque(todo)
    work_root = Path(directories["work"])

    def kill_slot(slot: dict) -> None:
        proc = slot["proc"]
        worker_pid = proc.pid
        if proc.is_alive():
            proc.terminate()
            proc.join(3)
            if proc.is_alive():
                proc.kill()
                proc.join(2)
        if slot["pid"] and worker_pid:
            shutil.rmtree(work_root / f"{slot['pid']}_{worker_pid}", ignore_errors=True)
        for q_obj in (slot["task_q"], slot["result_q"]):
            try:
                q_obj.close()
                q_obj.cancel_join_thread()
            except Exception:
                pass

    def spawn_slot(startup_timeout: float = 30.0) -> dict:
        task_q = multiprocessing.Queue()
        result_q = multiprocessing.Queue()
        proc = multiprocessing.Process(
            target=_worker_loop,
            args=(task_q, result_q, events, papers, directories, compact),
            daemon=True,
        )
        slot = {"proc": proc, "task_q": task_q, "result_q": result_q, "pid": None, "started": 0.0}
        proc.start()
        deadline = time.perf_counter() + startup_timeout
        while True:
            try:
                tag, payload = result_q.get(timeout=0.05)
                if tag == "ready":
                    return slot
                if tag == "init_error":
                    kill_slot(slot)
                    raise RuntimeError(f"Worker failed to initialize: {payload}")
            except queue.Empty:
                if not proc.is_alive():
                    exitcode = proc.exitcode
                    kill_slot(slot)
                    raise RuntimeError(f"Worker exited during startup (exitcode={exitcode})")
                if time.perf_counter() >= deadline:
                    kill_slot(slot)
                    raise RuntimeError(f"Worker timed out during startup ({startup_timeout:.0f}s)")

    slots: list[dict] = []
    max_consecutive_crashes = max(4, workers * 2)
    consecutive_crashes = 0
    try:
        for _ in range(workers):
            slots.append(spawn_slot())
        while pending or any(s["pid"] is not None for s in slots):
            progressed = False
            for idx, slot in enumerate(slots):
                if slot["pid"] is None and pending:
                    pid = pending.popleft()
                    slot["pid"] = pid
                    slot["started"] = time.perf_counter()
                    slot["task_q"].put(pid)
                    progressed = True

                if slot["pid"] is None:
                    continue

                try:
                    msg_item = slot["result_q"].get_nowait()
                except queue.Empty:
                    msg_item = None

                if msg_item is not None:
                    tag, payload = msg_item
                    if tag == "outcome":
                        slot["pid"] = None
                        consecutive_crashes = 0
                        record_fn(payload)
                        progressed = True
                        continue

                now = time.perf_counter()
                elapsed = now - slot["started"]
                timed_out = pub_timeout > 0 and elapsed >= pub_timeout
                crashed = not slot["proc"].is_alive()
                if timed_out or crashed:
                    pid = slot["pid"]
                    code = "STAGE_TIMEOUT" if timed_out else "WORKER_CRASHED"
                    msg = (
                        f"Publication timed out after {elapsed:.1f}s (limit={pub_timeout:.0f}s)"
                        if timed_out else
                        f"Worker exited unexpectedly (exitcode={slot['proc'].exitcode})"
                    )
                    kill_slot(slot)
                    events.put(("issue", {
                        "stage": None,
                        "publication": pid,
                        "version": None,
                        "level": "error",
                        "code": code,
                        "message": msg,
                    }))
                    events.put(("pub_done", pid, {
                        "status": "failed", "refs_raw": 0, "refs_unique": 0,
                        "bib_skipped": 0, "nodes_before": 0, "nodes_after": 0,
                    }))
                    record_fn({
                        "publication": pid, "status": "failed", "versions": 0,
                        "parse": {}, "cleanup": {}, "references": {},
                        "reference_paper": None, "reference_errors": b"",
                        "result": None, "cite_map": {}, "bibtex": "",
                        "error": f"{code}: {msg}", "issues": [],
                        "stages": {}, "elapsed": elapsed,
                    })
                    if timed_out:
                        consecutive_crashes = 0
                    else:
                        consecutive_crashes += 1
                        if consecutive_crashes >= max_consecutive_crashes:
                            raise RuntimeError(
                                f"Aborting pool after {consecutive_crashes} consecutive worker crashes (last: {msg})"
                            )
                    slots[idx] = spawn_slot()
                    progressed = True

            if not progressed:
                time.sleep(0.02)
    finally:
        for slot in slots:
            if slot["pid"] is None and slot["proc"].is_alive():
                try:
                    slot["task_q"].put(None)
                except Exception:
                    pass
                slot["proc"].join(3)
            kill_slot(slot)


def main(argv=None) -> int:
    args = parse_args(argv)
    from dedup_fulltext.runner import _Totals, _write_json_atomic
    from reference_pipeline.exporting.reference_output_layout import (
        PAPER_OUTPUT_GROUPS, move_legacy_reference_reports, reference_reports_dir,
    )
    from reference_pipeline.main import _write_reference_issue_array, _write_reference_statistics
    from reference_pipeline.manual_retry import _summarize

    # Fail fast before spawning workers (also catches stale sys.modules after git pull under %run).
    try:
        _get_worker_ctx()
    except ImportError as exc:
        logger.error(
            "[M2] Failed to import pipeline stages (%s). "
            "If you used '%%run run_m2.py' in Colab/Jupyter after git pull, "
            "restart the runtime or run '!python run_m2.py' instead.",
            exc,
        )
        return 1

    papers = (args.papers_dir or (PAPERS if PAPERS.is_dir() else ROOT / "papers")).resolve()
    references = args.reference_output.resolve()
    names = _select(args, papers)
    if papers.is_relative_to(references) or references.is_relative_to(papers):
        raise SystemExit("--reference-output must be separate from the paper source directory")
    if not names:
        logger.error("[M2] No publications found in %s.", papers)
        return 1
    selected = set(names)
    out_dir = DEDUP
    if args.limit:
        out_dir = DEDUP / f"limit_{args.limit}"
    elif args.paper_id:
        out_dir = DEDUP / f"paper_{args.paper_id}"
    full_run = not (args.limit or args.paper_id)
    reference_export = references if full_run else out_dir
    bibtex_out = reference_export / "bibtex.jsonl"
    ref_statistics = reference_export / "reference_statistics.json"
    reports = reference_reports_dir(reference_export)
    if full_run:
        move_legacy_reference_reports(references)
    for group in PAPER_OUTPUT_GROUPS:
        (references / group).mkdir(parents=True, exist_ok=True)
    directories = {k: str(v) for k, v in (("work", WORK), ("parsed", PARSED), ("cleaned", CLEANED),
                                           ("references", references))}
    scope = [str(papers), str(references)]
    shutil.rmtree(WORK, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)

    spool = _Spool(out_dir / "_spool", args.restart)
    # Old checkpoints cannot supply the reference metadata used in the new statistics.
    todo = [n for n in names if spool.index.get(n, {}).get("reference_scope") != scope]
    resumed = len(names) - len(todo)
    if not args.no_heavy_first and len(todo) > 1:
        logger.info("[M2] Measuring %d publications to schedule the heaviest first...", len(todo))
        weight = {n: _publication_weight(papers / n) for n in todo}
        todo.sort(key=lambda n: (-weight[n], n))
    workers = max(1, min(args.workers, len(todo) or 1))

    final_table_paths = [
        out_dir / "elements.jsonl",
        out_dir / "hierarchy.jsonl",
        out_dir / "coverage.jsonl",
        bibtex_out,
        out_dir / "dedup_summary.json",
        ref_statistics,
    ]
    measurement = benchmark.Benchmark(ROOT, workers, [PARSED, CLEANED, references, out_dir], final_table_paths)
    measurement.start()
    counts, failures = {"ok": 0, "empty": 0, "failed": 0}, []
    issue_counts = {name: {"warning": 0, "error": 0} for name in STAGE_NAMES}
    issue_code_counts: dict[str, Counter[str]] = {name: Counter() for name in STAGE_NAMES}
    issue_publications = {name: set() for name in STAGE_NAMES}
    log_mode = "w" if args.restart else "a"
    issue_files = {name: (LOGS / f"{name.lower()}_errors.jsonl").open(log_mode, encoding="utf-8")
                   for name in STAGE_NAMES}
    started = time.perf_counter()
    logger.info("[M2] Starting pipeline (workers=%d, todo=%d, resumed=%d).", workers, len(todo), resumed)
    code = 0
    completed = False
    events = multiprocessing.Queue()
    watcher = threading.Thread(
        target=_watch, name="m2-progress", daemon=True,
        args=(events, len(todo), started, issue_counts, issue_code_counts, issue_publications, issue_files))
    watcher.start()

    def record(outcome: dict) -> None:
        pid = outcome["publication"]
        measurement.record(pid, outcome["elapsed"], outcome["stages"], outcome["status"], outcome["versions"])
        if outcome["status"] == "failed":
            counts["failed"] += 1
            failures.append({"publication": pid, "error": outcome["error"]})
            return  # not spooled: the next run tries it again
        result = outcome["result"]
        chunks = {"bibtex": outcome["bibtex"].encode("utf-8"), "reference_errors": outcome["reference_errors"]}
        meta = {"status": outcome["status"], "versions": outcome["versions"], "parse": outcome["parse"],
                "cite_renames": len(outcome["cite_map"]), "references": outcome["references"], "stats": None,
                "reference_paper": outcome["reference_paper"], "reference_scope": scope}
        if result is not None:
            chunks["elements"] = _rows(result["elements"])
            chunks["hierarchy"] = _rows(result["hierarchy"])
            chunks["coverage"] = _rows([{k: result[k] for k in (
                "publication_key", "arxiv_id", "version_count", "ok_versions", "empty_versions", "versions")}])
            meta.update(stats=result["stats"], version_count=result["version_count"],
                        ok_versions=result["ok_versions"], empty_versions=result["empty_versions"])
        spool.add(pid, chunks, meta)
        counts[outcome["status"]] += 1

    try:
        if todo:
            _run_worker_pool(
                todo, workers, str(papers), directories,
                not args.keep_container_text, events, max(0.0, float(args.pub_timeout)), record,
            )
        events.put(None)  # every worker has exited: flush the remaining progress lines
        watcher.join()

        # Final tables in sorted publication order (rows of one publication keep their order).
        keys = sorted(k for k in spool.index if k in selected and spool.index[k].get("reference_scope") == scope)
        for table in ("elements", "hierarchy", "coverage"):
            spool.assemble(keys, table, out_dir / f"{table}.jsonl")
        bibtex_out.parent.mkdir(parents=True, exist_ok=True)
        spool.assemble(keys, "bibtex", bibtex_out)
        # Keep the reference root compact while retaining reports for follow-up runs.
        field_report = reports / "reference_field_errors.jsonl"
        spool.assemble(keys, "reference_errors", field_report)
        paper_reports = {
            key: record for key in keys if (record := spool.index[key].get("reference_paper")) is not None
        }
        reference_summary, no_ref_ids = _summarize(paper_reports, field_report)
        _write_json_atomic(reports / "reference_processing_summary.json", {
            "summary": reference_summary, "papers": paper_reports,
        })
        (reports / "no_reference_paper_ids.json").write_text(
            json.dumps(no_ref_ids, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
        with (reports / "reference_field_errors.json").open("w", encoding="utf-8", newline="\n") as stream:
            _write_reference_issue_array(field_report, stream)
        _write_reference_statistics(ref_statistics, reference_summary, root_dir=PARSED.resolve(),
                                    papers_dir=papers, max_papers=args.limit)

        everyone, multi = _Totals(), _Totals()
        versions = ok_versions = empty_versions = 0
        refs_raw_total = refs_unique_total = bib_seen_total = bib_skipped_total = 0
        status_counts = {"ok": 0, "empty": 0, "failed": counts["failed"]}
        parse_status_counts: dict[str, int] = {"ok": 0, "partial": 0, "failed": 0, "empty": 0}
        for key in keys:
            meta = spool.index[key]
            status_counts[meta["status"]] += 1
            for p_status, p_count in (meta.get("parse") or {}).items():
                parse_status_counts[p_status] = parse_status_counts.get(p_status, 0) + int(p_count)
            ref_meta = meta.get("references") or {}
            refs_raw_total += ref_meta.get("raw", 0)
            refs_unique_total += ref_meta.get("unique", 0)
            bib_seen_total += ref_meta.get("bib_entries_seen", 0)
            bib_skipped_total += ref_meta.get("bib_entries_skipped_uncited", 0)
            if meta.get("stats"):
                everyone.add(meta["stats"])
                if meta["ok_versions"] >= 2:
                    multi.add(meta["stats"])
                versions += meta["version_count"]
                ok_versions += meta["ok_versions"]
                empty_versions += meta["empty_versions"]
        parse_total = sum(parse_status_counts.values())
        parse_success_rate_pct = round(100.0 * parse_status_counts["ok"] / parse_total, 2) if parse_total else 0.0
        all_report = everyone.report()
        summary = {
            "stage": "m2_parallel_pipeline",
            "workers": workers,
            "publications": len(names),
            "resumed_publications": resumed,
            "publication_status": status_counts,
            "parse_status_counts": parse_status_counts,
            "parse_success_rate_pct": parse_success_rate_pct,
            "failures": failures,
            "coverage": {"versions": versions, "versions_with_elements": ok_versions,
                         "empty_versions": empty_versions},
            "references": {
                "raw": refs_raw_total,
                "unique": refs_unique_total,
                "bib_entries_seen": bib_seen_total,
                "bib_entries_skipped_uncited": bib_skipped_total,
            },
            "all_publications": all_report,
            "multi_version_publications": multi.report(),
            "issues_by_stage": {
                name: {
                    **issue_counts[name],
                    "publications": len(issue_publications[name]),
                    "top_codes": dict(issue_code_counts[name].most_common(5)),
                }
                for name in STAGE_NAMES
            },
        }
        _write_json_atomic(out_dir / "dedup_summary.json", summary)
        code = 1 if counts["failed"] else 0
        completed = True
        elapsed = time.perf_counter() - started
        ref_pct = ((refs_raw_total - refs_unique_total) / refs_raw_total * 100.0) if refs_raw_total else 0.0
        logger.info("[M2] Completed in %.1fs (workers=%d, resumed=%d)", elapsed, workers, resumed)
        logger.info("[M2] Publications : %d total | %d ok | %d empty | %d failed",
                    len(names), status_counts["ok"], status_counts["empty"], status_counts["failed"])
        logger.info("[M2] References   : %s raw -> %s unique (-%.1f%%) | uncited .bib skipped: %s",
                    f"{refs_raw_total:,}", f"{refs_unique_total:,}", ref_pct, f"{bib_skipped_total:,}")
        logger.info("[M2] Fulltext     : %s -> %s nodes (-%.1f%%)",
                    f"{all_report['nodes_before']:,}", f"{all_report['nodes_after']:,}",
                    all_report["node_reduction_pct"])
        logger.info("[M2] Issues by stage (details: %s):", LOGS)
        for name in STAGE_NAMES:
            top = ", ".join(f"{c}={n}" for c, n in issue_code_counts[name].most_common(3))
            extra = f" | top: {top}" if top else ""
            logger.info("  %-15s: %3d errors, %3d warnings (%d pubs)%s",
                        name, issue_counts[name]["error"], issue_counts[name]["warning"],
                        len(issue_publications[name]), extra)
        logger.info("[M2] Reference export: %s", reference_export)
        logger.info("[M2] Full-text export: %s", out_dir)
    except RuntimeError as exc:
        logger.error("[M2] Aborted: %s", exc)
        code = 1
    except KeyboardInterrupt:
        logger.info("[M2] Interrupted: run the same command again to resume.")
        code = 130
    finally:
        if watcher.is_alive():
            events.put(None)
            watcher.join(5)
        for handle in issue_files.values():
            handle.close()
        spool.close()
        if completed and not counts["failed"] and not args.keep_spool:
            shutil.rmtree(out_dir / "_spool", ignore_errors=True)
        shutil.rmtree(WORK, ignore_errors=True)
        try:
            measurement.finish({"publication_status": counts, "exit_code": code, "completed": completed})
        except Exception as exc:
            logger.warning("[BENCHMARK] Save failed: %s.", type(exc).__name__)
    logger.info("[M2] Finished in %.1fs%s.", time.perf_counter() - started,
                " with errors" if code else "")
    return code


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s", force=True)
    raise SystemExit(main())
