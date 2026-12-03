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
from collections import Counter  # noqa: F401
import json
import logging
import multiprocessing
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
from m2.publication import (  # noqa: E402, F401
    _format_dedup_issue,
    _get_worker_ctx,
    process_publication,
)
from m2.spool import (  # noqa: E402
    SPOOL_FLUSH_EVERY,
    TABLES,
    _Spool,
    _publication_weight,
    _rows,
)
from m2.worker_pool import (  # noqa: E402
    DEFAULT_PUB_TIMEOUT_SEC,
    HEARTBEAT_INTERVAL_SEC,
    MAX_CONSOLE_ERRORS_PER_CODE,
    PROGRESS_EVERY,
    PROGRESS_INTERVAL_SEC,
    STAGE_NAMES,
    _run_worker_pool,
    _watch,
)

logger = logging.getLogger("run_m2")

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
