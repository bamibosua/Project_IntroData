"""Per-publication worker stage execution (PARSE -> CLEANUP -> DEDUP_REF -> DEDUP_FULLTEXT)."""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import time

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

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
        from m2.parsing.runner import _code_signature, parse_publication_fast
        from m2.cleanup_normalize import cleanup_leaves
        from m2.dedup_fulltext.engine import deduplicate_publication
        from m2.reference_pipeline.main import process_single_paper
        from m2.reference_pipeline.exporting.reference_output_layout import paper_output_paths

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

