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

Inputs : data/output/papers/<pub>/vN/...        (Milestone 1)
Outputs: data/output/parsed_structure/<pub>/vN/{outline.json,merged.tex}
         data/output/cleaned_structure/<pub>/vN/cleaned_nodes.json
         data/output/reference_output/papers_with_ref|papers_without_ref/.../<pub>/{references.bib,cite_map.json}
         data/output/reference_output/bibtex.jsonl
         data/output/dedup_fulltext/{elements,hierarchy,coverage}.jsonl, dedup_summary.json
         data/output/benchmark/m2_benchmark_*.json, data/output/m2_logs/<stage>_errors.jsonl

Usage: python run_m2.py [--workers 2] [--limit N] [--paper-id ID] [--restart] [--no-heavy-first]
"""

from __future__ import annotations

import argparse
from collections import deque
import contextlib
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
import io
import json
import logging
import multiprocessing
import os
from pathlib import Path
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

DATA = ROOT / "data" / "output"
PAPERS = DATA / "papers"
PARSED = DATA / "parsed_structure"
CLEANED = DATA / "cleaned_structure"
REFERENCES = DATA / "reference_output"
DEDUP = DATA / "dedup_fulltext"
SPOOL = DEDUP / "_spool"
WORK = DATA / "_m2_work"
LOGS = DATA / "m2_logs"  # <stage>_errors.jsonl, one file per stage
PROGRESS_EVERY = 50
TABLES = ("elements", "hierarchy", "coverage", "bibtex")


def _version_number(path: Path) -> int:
    return int(path.name[1:])


def _publish(source: Path, destination: Path) -> None:
    """Replace destination with source (one publication directory)."""
    if destination.exists():
        shutil.rmtree(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(destination))


_EVENTS = None  # multiprocessing queue shared with the parent, set in each worker


def _init_worker(events) -> None:
    global _EVENTS
    _EVENTS = events


def _emit(*event) -> None:
    if _EVENTS is not None:
        _EVENTS.put(event)


def _quiet(function, *args, **kwargs):
    """Call a stage that prints progress and discard its output (many workers run at once)."""
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return function(*args, **kwargs)


# ------------------------------------------------------------------------------------------ worker


def process_publication(pid: str, papers: str, directories: dict, compact: bool = True) -> dict:
    """Worker: all four stages for one publication. Returns small picklable results."""
    from parsing.runner import run as parse_run
    from cleanup_normalize import cleanup_leaves
    from dedup_fulltext.engine import deduplicate_publication
    from reference_pipeline.main import process_dataset, publication_id
    from reference_pipeline.exporting.reference_output_layout import iter_paper_output_dirs, paper_output_paths

    started = time.perf_counter()
    stages: dict[str, float] = {}
    outcome = {"publication": pid, "status": "ok", "versions": 0, "parse": {}, "cleanup": {},
               "references": {}, "result": None, "cite_map": {}, "bibtex": "", "error": None, "issues": []}
    stage = "PARSE"
    finished_stages: set[str] = set()

    def issue(stage_name, version, level, message):
        item = {"stage": stage_name, "publication": pid, "version": version,
                "level": level, "message": message}
        outcome["issues"].append(item)
        _emit("issue", item)  # shown immediately, not when the whole publication ends

    def stage_done(stage_name, nodes=None):
        if stage_name not in finished_stages:
            finished_stages.add(stage_name)
            _emit("done", stage_name, pid, nodes)

    work = Path(directories["work"]) / f"{pid}_{os.getpid()}"
    parsed, cleaned, ref_work = work / "parsed", work / "cleaned", work / "references"
    try:
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)

        # 1. Multi-file gathering + hierarchy outline (parsing).
        stage = "PARSE"
        t = time.perf_counter()
        _quiet(parse_run, Path(papers), parsed, paper_id=pid, force=True)
        stages["parse"] = time.perf_counter() - t
        stage_done("PARSE")
        try:
            summary = json.loads((parsed / "summary.json").read_text(encoding="utf-8"))
            outcome["parse"] = summary.get("status_counts", {})
            outcome["versions"] = summary.get("versions_seen", 0)
        except (OSError, ValueError):
            pass
        pub_parsed = parsed / pid
        version_dirs = sorted((p for p in pub_parsed.glob("v*") if p.is_dir()), key=_version_number)
        for version_dir in version_dirs:
            try:
                record = json.loads((version_dir / "outline.json").read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                issue("PARSE", _version_number(version_dir), "error", f"outline.json unreadable: {exc}")
                continue
            if record.get("status") in ("partial", "failed"):
                codes = sorted({d.get("code", "?") for d in record.get("diagnostics", [])
                                if d.get("affects_completeness")}) or ["no completeness diagnostics"]
                issue("PARSE", _version_number(version_dir),
                      "error" if record["status"] == "failed" else "warning",
                      record["status"] + ": " + ", ".join(codes))

        # 2. Cleanup / normalization into leaf nodes.
        stage = "CLEANUP"
        t = time.perf_counter()
        pairs = cleanup_leaves.discover(parsed, allow_empty=True)
        if pairs:
            result = _quiet(cleanup_leaves.run_pairs, pairs, cleaned)
            outcome["cleanup"] = {"successful_or_empty": result.get("successful_or_empty_versions", 0),
                                  "failed": result.get("failed_versions", 0)}
            for record in result.get("failed_records", []):
                if record.get("input_status") == "failed":
                    continue  # already reported by the PARSE stage
                issue("CLEANUP", record.get("version"), "error", str(record.get("reason")))
        stages["cleanup"] = time.perf_counter() - t
        stage_done("CLEANUP")

        # 3. Reference extraction + cross-version reference deduplication (reference_pipeline).
        stage = "DEDUP_REF"
        t = time.perf_counter()
        cite_map: dict[str, str] = {}
        if pub_parsed.is_dir():
            _quiet(process_dataset, parsed, ref_work, papers_dir=Path(papers))
            try:
                report = json.loads((ref_work / "reference_processing_summary.json").read_text(encoding="utf-8"))
                paper = report.get("papers", {}).get(pid, {})
            except (OSError, ValueError):
                paper = {}
            for version, info in paper.get("versions", {}).items():
                code = info.get("reference_issue")
                try:
                    number = int(version.lstrip("v"))
                except ValueError:
                    number = None
                if code in ("REFERENCE_PARSE_FAILED", "REFERENCE_SOURCE_READ_ERROR"):
                    checks = ", ".join(f"{k}={v}" for k, v in info.get("source_checks", {}).items())
                    issue("DEDUP_REF", number, "error", f"{code}: {checks}")
                for message in info.get("errors", []):
                    issue("DEDUP_REF", number, "warning", str(message))
            for item in paper.get("dedup_issues", []):
                level = "error" if str(item.get("level", "")).lower() in ("error", "critical") else "warning"
                details = {k: v for k, v in item.items() if k not in ("level", "code")}
                issue("DEDUP_REF", None, level, f"{item.get('code')}: {json.dumps(details, ensure_ascii=False)}")
            if paper.get("ambiguous_citation_keys"):
                issue("DEDUP_REF", None, "warning", "citation keys reused for different references across "
                      "versions, not renamed: " + "; ".join(
                          k + " -> " + "/".join(v) for k, v in paper["ambiguous_citation_keys"].items()))
            if paper.get("raw_references"):
                outcome["references"] = {"raw": paper["raw_references"], "unique": paper.get("unique_references", 0)}
            jsonl = ref_work / "bibtex.jsonl"
            if jsonl.is_file():
                outcome["bibtex"] = jsonl.read_text(encoding="utf-8")
            folders = list(iter_paper_output_dirs(ref_work))
            for folder in folders:
                if folder.name == pid:
                    try:
                        data = json.loads((folder / "cite_map.json").read_text(encoding="utf-8"))
                        cite_map = {k: v for k, v in (data.get(publication_id(pid)) or {}).items() if k != v}
                    except (OSError, ValueError):
                        pass
            references_root = Path(directories["references"])
            for old in paper_output_paths(references_root, pid):  # a paper may change group between runs
                if old.exists():
                    shutil.rmtree(old, ignore_errors=True)
            for folder in folders:
                _publish(folder, references_root / folder.relative_to(ref_work))
        outcome["cite_map"] = cite_map
        stages["dedup_ref"] = time.perf_counter() - t
        stage_done("DEDUP_REF")

        # 4. Full-text deduplication across the versions of this publication.
        stage = "DEDUP_FULLTEXT"
        t = time.perf_counter()
        docs = []
        for node_file in sorted((cleaned / pid).glob("v*/cleaned_nodes.json"),
                                key=lambda p: _version_number(p.parent)):
            doc = json.loads(node_file.read_text(encoding="utf-8"))
            doc["version"] = _version_number(node_file.parent)
            docs.append(doc)
        nodes_pair = (0, 0)
        if docs:
            outcome["result"] = deduplicate_publication(
                pid, docs, cite_key_map=cite_map or None, compact_containers=compact)
            stats = outcome["result"]["stats"]
            nodes_pair = (stats["nodes_before"], stats["nodes_after"])
            for field, text in (("orphan_edges", "edges skipped (parent missing)"),
                                ("leaf_mismatch_versions", "versions whose leaf count differs from cleanup"),
                                ("duplicate_versions", "duplicate version documents skipped")):
                if stats.get(field):
                    issue("DEDUP_FULLTEXT", None, "warning", f"{stats[field]} {text}")
        stages["dedup_fulltext"] = time.perf_counter() - t
        stage_done("DEDUP_FULLTEXT", nodes_pair)

        # Publish per-publication artifacts only after every stage succeeded.
        if pub_parsed.exists():
            _publish(pub_parsed, Path(directories["parsed"]) / pid)
        if (cleaned / pid).exists():
            _publish(cleaned / pid, Path(directories["cleaned"]) / pid)
        if not docs:
            outcome["status"] = "empty"
    except Exception as exc:  # one broken publication must not stop the corpus
        outcome["status"] = "failed"
        outcome["error"] = f"{type(exc).__name__}: {exc}"
        issue(stage, None, "error", "stage aborted: " + outcome["error"])
    finally:
        shutil.rmtree(work, ignore_errors=True)
        for name in STAGE_NAMES:  # an aborted publication still counts as handled by every stage
            stage_done(name)
    outcome["stages"] = stages
    outcome["elapsed"] = time.perf_counter() - started
    return outcome


# ------------------------------------------------------------------------------- progress (parent)


def _watch(events, total, started, issue_counts, issue_publications, issue_files) -> None:
    """Parent thread: every stage counts the publications it has finished on its own, reports every
    PROGRESS_EVERY of them, and prints errors/warnings of that stage the moment they happen."""
    finished = dict.fromkeys(STAGE_NAMES, 0)
    dedup_nodes = [0, 0]  # [before, after] cumulative for DEDUP_FULLTEXT
    while True:
        event = events.get()
        if event is None:
            return
        if event[0] == "issue":
            item = event[1]
            issue_counts[item["stage"]][item["level"]] += 1
            issue_publications[item["stage"]].add(item["publication"])
            issue_files[item["stage"]].write(json.dumps(item, ensure_ascii=False) + "\n")
            issue_files[item["stage"]].flush()
            where = item["publication"] + (f" v{item['version']}" if item["version"] else "")
            (logger.error if item["level"] == "error" else logger.warning)(
                "[%s] %s %s: %s", item["stage"], item["level"].upper(), where, item["message"])
            continue
        name = event[1]
        nodes = event[3] if len(event) > 3 else None
        if name == "DEDUP_FULLTEXT" and nodes is not None:
            dedup_nodes[0] += nodes[0]
            dedup_nodes[1] += nodes[1]
        finished[name] += 1
        count = finished[name]
        if count % PROGRESS_EVERY == 0 or count == total:
            elapsed = time.perf_counter() - started
            rate = count / elapsed if elapsed else 0.0
            extra = f" | {dedup_nodes[0]:,} -> {dedup_nodes[1]:,} nodes" if name == "DEDUP_FULLTEXT" else ""
            logger.info("[%s] %d/%d publications%s | %d errors, %d warnings | %.1f pub/s, ETA %.0fs",
                        name, count, total, extra, issue_counts[name]["error"], issue_counts[name]["warning"],
                        rate, (total - count) / rate if rate else 0.0)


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

    def add(self, key: str, chunks: dict[str, bytes], meta: dict) -> None:
        offsets = {}
        for table in TABLES:
            data = chunks.get(table, b"")
            offsets[table] = [self.size[table], len(data)]
            if data:
                self.files[table].write(data)
                self.files[table].flush()
                self.size[table] += len(data)
        record = {"key": key, "offsets": offsets, **meta}
        self.index[key] = record
        self.index_file.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.index_file.flush()

    def assemble(self, keys: list[str], table: str, destination: Path) -> None:
        """Copy the rows of `keys` (already sorted) into `destination`, atomically."""
        self.files[table].flush()
        tmp = destination.with_name(destination.name + ".tmp")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tmp.open("wb") as out, (self.dir / f"{table}.bin").open("rb") as source:
            for key in keys:
                offset, length = self.index[key]["offsets"][table]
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


def _select(args) -> list[str]:
    if not PAPERS.is_dir():
        raise SystemExit(f"Input directory does not exist: {PAPERS}")
    names = sorted(p.name for p in PAPERS.iterdir() if p.is_dir())
    if args.paper_id:
        names = [n for n in names if n == args.paper_id]
    return names[: args.limit] if args.limit else names


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Run Milestone 2 in parallel per publication.")
    parser.add_argument("--workers", type=int, default=2, help="worker processes (default: 2, the Colab CPU)")
    parser.add_argument("--limit", type=int, help="only the first N publications (tables go to dedup_fulltext/limit_N)")
    parser.add_argument("--paper-id", help="only this publication directory name")
    parser.add_argument("--restart", action="store_true", help="discard the spool and process everything again")
    parser.add_argument("--no-heavy-first", action="store_true", help="keep alphabetical submission order")
    parser.add_argument("--keep-container-text", action="store_true",
                        help="store full text in paragraphs/lists/items as well")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    from dedup_fulltext.runner import _Totals, _write_json_atomic

    names = _select(args)
    if not names:
        logger.error("[M2] No publications found in %s.", PAPERS)
        return 1
    selected = set(names)
    out_dir = DEDUP
    if args.limit:
        out_dir = DEDUP / f"limit_{args.limit}"
    elif args.paper_id:
        out_dir = DEDUP / f"paper_{args.paper_id}"
    directories = {k: str(v) for k, v in (("work", WORK), ("parsed", PARSED), ("cleaned", CLEANED),
                                           ("references", REFERENCES))}
    shutil.rmtree(WORK, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)

    spool = _Spool(out_dir / "_spool", args.restart)
    todo = [n for n in names if n not in spool.index]
    resumed = len(names) - len(todo)
    if not args.no_heavy_first and len(todo) > 1:
        logger.info("[M2] Measuring %d publications to schedule the heaviest first...", len(todo))
        weight = {n: _publication_weight(PAPERS / n) for n in todo}
        todo.sort(key=lambda n: (-weight[n], n))
    workers = max(1, min(args.workers, len(todo) or 1))

    measurement = benchmark.Benchmark(ROOT, workers, [PARSED, CLEANED, REFERENCES, DEDUP])
    measurement.start()
    counts, failures = {"ok": 0, "empty": 0, "failed": 0}, []
    issue_counts = {name: {"warning": 0, "error": 0} for name in STAGE_NAMES}
    issue_publications = {name: set() for name in STAGE_NAMES}
    issue_files = {name: (LOGS / f"{name.lower()}_errors.jsonl").open("w", encoding="utf-8")
                   for name in STAGE_NAMES}
    started = time.perf_counter()
    logger.info("[M2] Starting parse, cleanup, dedup_ref and dedup_fulltext: %d publications to process "
                "(%d already done), %d workers.", len(todo), resumed, workers)
    code = 0
    completed = False
    events = multiprocessing.Queue()
    watcher = threading.Thread(
        target=_watch, name="m2-progress", daemon=True,
        args=(events, len(todo), started, issue_counts, issue_publications, issue_files))
    watcher.start()

    def record(outcome: dict) -> None:
        pid = outcome["publication"]
        measurement.record(pid, outcome["elapsed"], outcome["stages"], outcome["status"], outcome["versions"])
        if outcome["status"] == "failed":
            counts["failed"] += 1
            failures.append({"publication": pid, "error": outcome["error"]})
            return  # not spooled: the next run tries it again
        result = outcome["result"]
        chunks = {"bibtex": outcome["bibtex"].encode("utf-8")}
        meta = {"status": outcome["status"], "versions": outcome["versions"],
                "cite_renames": len(outcome["cite_map"]), "stats": None}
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
            with ProcessPoolExecutor(max_workers=workers, initializer=_init_worker, initargs=(events,)) as pool:
                queue, running = deque(todo), set()
                window = workers * 2  # a small backlog keeps memory flat and the heaviest jobs first

                def fill():
                    while queue and len(running) < window:
                        running.add(pool.submit(process_publication, queue.popleft(), str(PAPERS), directories,
                                                not args.keep_container_text))

                fill()
                while running:
                    finished, running = wait(running, return_when=FIRST_COMPLETED)
                    for future in finished:
                        record(future.result())
                    fill()
        events.put(None)  # every worker has exited: flush the remaining progress lines
        watcher.join()

        # Final tables in sorted publication order (rows of one publication keep their order).
        keys = sorted(k for k in spool.index if k in selected)
        for table in ("elements", "hierarchy", "coverage"):
            spool.assemble(keys, table, out_dir / f"{table}.jsonl")
        bibtex_out = out_dir / "bibtex.jsonl" if (args.limit or args.paper_id) else REFERENCES / "bibtex.jsonl"
        bibtex_out.parent.mkdir(parents=True, exist_ok=True)
        spool.assemble(keys, "bibtex", bibtex_out)

        everyone, multi = _Totals(), _Totals()
        versions = ok_versions = empty_versions = 0
        status_counts = {"ok": 0, "empty": 0, "failed": counts["failed"]}
        for key in keys:
            meta = spool.index[key]
            status_counts[meta["status"]] += 1
            if meta.get("stats"):
                everyone.add(meta["stats"])
                if meta["ok_versions"] >= 2:
                    multi.add(meta["stats"])
                versions += meta["version_count"]
                ok_versions += meta["ok_versions"]
                empty_versions += meta["empty_versions"]
        summary = {
            "stage": "m2_parallel_pipeline",
            "workers": workers,
            "publications": len(names),
            "resumed_publications": resumed,
            "publication_status": status_counts,
            "failures": failures,
            "coverage": {"versions": versions, "versions_with_elements": ok_versions,
                         "empty_versions": empty_versions},
            "all_publications": everyone.report(),
            "multi_version_publications": multi.report(),
            "issues_by_stage": {name: {**issue_counts[name], "publications": len(issue_publications[name])}
                                for name in STAGE_NAMES},
        }
        _write_json_atomic(out_dir / "dedup_summary.json", summary)
        code = 1 if counts["failed"] else 0
        completed = True
        logger.info("[M2] Issues by stage (details in %s):", LOGS)
        for name in STAGE_NAMES:
            logger.info("[%s] %d errors, %d warnings in %d publications.", name,
                        issue_counts[name]["error"], issue_counts[name]["warning"],
                        len(issue_publications[name]))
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
