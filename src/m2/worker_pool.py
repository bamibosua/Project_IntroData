"""Multiprocessing worker pool, watchdog timeout recovery, and progress/issue watcher."""
from __future__ import annotations

from collections import Counter, deque
import json
import logging
import multiprocessing
from pathlib import Path
import queue
import shutil
import time

from .publication import _worker_loop

logger = logging.getLogger("run_m2")
STAGE_NAMES = ("PARSE", "CLEANUP", "DEDUP_REF", "DEDUP_FULLTEXT")
PROGRESS_EVERY = 50
PROGRESS_INTERVAL_SEC = 15.0
HEARTBEAT_INTERVAL_SEC = 30.0
MAX_CONSOLE_ERRORS_PER_CODE = 5
DEFAULT_PUB_TIMEOUT_SEC = 180.0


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

