"""Reprocess papers classified as hand-written bibliographies in an existing output."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from shutil import copy2
from tempfile import TemporaryDirectory

from .exporting.reference_output_layout import (
    MANUAL_REFERENCES, NO_REF_GROUPS, PAPER_OUTPUT_GROUPS, PAPERS_WITHOUT_REF,
    REFERENCE_AUXILIARY_REPORTS, move_legacy_reference_reports, paper_output_paths, reference_reports_dir,
)


_BIBTEX = "bibtex.jsonl"
_ERRORS = "reference_field_errors.jsonl"
_SUMMARY = "reference_processing_summary.json"
_STATS = "reference_statistics.json"
_NO_REFS = "no_reference_paper_ids.json"
_ERROR_ARRAY = "reference_field_errors.json"


def _merge_jsonl(current: Path, changes: Path, destination: Path, selected: set[str]) -> int:
    # Keep the original bytes for the other papers, including their citation keys.
    count = 0
    with current.open("rb") as original, changes.open("rb") as new, destination.open("wb") as output:
        for line in original:
            if json.loads(line)["arxiv_id"] not in selected:
                output.write(line)
                count += 1
        for line in new:
            output.write(line)
            count += 1
    return count


def _summarize(papers: dict, errors: Path) -> tuple[dict, list[str]]:
    from .main import _percentage

    versions = [version for paper in papers.values() for version in paper["versions"].values()]
    no_refs = [id_ for id_, paper in papers.items() if paper["status"] == "no_refs"]
    with_refs = len(papers) - len(no_refs)
    raw = sum(paper["raw_references"] for paper in papers.values())
    unique = sum(paper["unique_references"] for paper in papers.values())
    removed = raw - unique
    error_papers = set()
    error_counts: Counter[str] = Counter()
    with errors.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            error_papers.add(row["arxiv_id"])
            if row["code"] == "FIELD_CHECK":
                error_counts.update(f"missing_{field}" for field in row["missing"])
                error_counts.update(row["suspicious"])
            else:
                error_counts[row["code"]] += 1

    return {
        "papers_total": len(papers),
        "papers_with_refs": with_refs,
        "papers_without_refs": len(no_refs),
        "versions_total": len(versions),
        "versions_recovered_from_papers_bib": sum(v["source"] == "papers/.bib" for v in versions),
        "versions_recovered_from_papers_bbl": sum(v["source"] == "papers/.bbl" for v in versions),
        "versions_without_refs": sum(not v["reference_count"] for v in versions),
        "bib_entries_seen": sum(paper["bib_entries_seen"] for paper in papers.values()),
        "bib_entries_skipped_uncited": sum(paper["bib_entries_skipped_uncited"] for paper in papers.values()),
        "references_before_dedup": raw,
        "references_after_dedup": unique,
        "references_removed_by_dedup": removed,
        "papers_with_refs_pct": _percentage(with_refs, len(papers)),
        "papers_without_refs_pct": _percentage(len(no_refs), len(papers)),
        "references_after_dedup_pct": _percentage(unique, raw),
        "references_removed_by_dedup_pct": _percentage(removed, raw),
        "papers_with_dedup_issues": sum(bool(paper["dedup_issues"]) for paper in papers.values()),
        "dedup_issue_counts": dict(sorted(Counter(
            issue["code"] for paper in papers.values() for issue in paper["dedup_issues"]
        ).items())),
        "papers_with_field_or_source_issues": len(error_papers),
        "field_or_source_issue_counts": dict(error_counts.most_common()),
        "reference_issue_counts": dict(sorted(Counter(
            v["reference_issue"] for v in versions if v.get("reference_issue")
        ).items())),
        "bbl_conversion_issue_counts": dict(sorted(Counter(
            issue["code"] for v in versions for issue in v.get("bbl_conversion_issues", [])
        ).items())),
        "papers_without_refs_by_group": dict(sorted(Counter(
            papers[id_]["no_ref_diagnosis"]["group"] or "unclassified" for id_ in no_refs
        ).items())),
    }, no_refs


def _running(output: Path) -> bool:
    return any(output.glob(".bibtex-*.tmp")) or any(output.glob(".reference-field-errors-*.tmp"))


def _signature(path: Path) -> tuple[int, int, int] | None:
    if path.exists():
        stat = path.stat()
        return stat.st_ino, stat.st_size, stat.st_mtime_ns
    return None


def _publish(output: Path, stage: Path, old_papers: dict, updates: dict, prepared: Path, snapshot: dict) -> None:
    # Validate all existing and new paths before any output is moved.
    moves = []
    reports = reference_reports_dir(output)
    changes = [
        (file, (reports if file.name in REFERENCE_AUXILIARY_REPORTS else output) / file.name)
        for file in prepared.iterdir()
    ]
    for id_, updated in updates.items():
        old = output / old_papers[id_]["output_dir"]
        new = output / updated["output_dir"]
        allowed = paper_output_paths(output, id_)
        if old not in allowed or new not in allowed or old.resolve() != old or new.resolve() != new:
            raise ValueError(f"Invalid output directory for paper {id_}")
        if not old.is_dir() or (old != new and new.exists()):
            raise ValueError(f"Unexpected output layout for paper {id_}")
        if old != new:
            moves.append((old, new))
        for name in ("references.bib", "cite_map.json"):
            if (old / name).resolve() != old / name:
                raise ValueError(f"Expected an ordinary output file for {id_}/{name}")
            changes.append((stage / updated["output_dir"] / name, new / name))

    backup = stage / "previous"
    if _running(output) or {path: _signature(path) for path in snapshot} != snapshot:
        raise RuntimeError("reference_output changed during processing. Retry after the active run finishes.")
    moved = []
    installed = []
    try:
        for previous, current in moves:
            current.parent.mkdir(parents=True, exist_ok=True)
            previous.rename(current)
            moved.append((previous, current))
        for fresh, current in changes:
            current.parent.mkdir(parents=True, exist_ok=True)
            saved = None
            if current.exists():
                saved = backup / current.relative_to(output.parent)
                saved.parent.mkdir(parents=True, exist_ok=True)
                copy2(current, saved)
            fresh.replace(current)
            installed.append((current, saved))
    except OSError:
        # Restore the previous reports and paper locations if a file is locked.
        for current, saved in reversed(installed):
            if saved:
                saved.replace(current)
            else:
                current.unlink()
        for previous, current in reversed(moved):
            current.rename(previous)
        raise


def retry_manual_references(
    root: Path, output: Path, papers_dir: Path | None,
    *, verbose: bool = False, error_limit: int | None = None, unclassified: bool = False,
) -> dict:
    from .main import _process_paper_dirs, _write_reference_issue_array, _write_reference_statistics, publication_id

    root, output = root.resolve(), output.resolve()
    papers_dir = papers_dir.resolve() if papers_dir is not None else None
    if not root.is_dir() or (papers_dir is not None and not papers_dir.is_dir()):
        raise FileNotFoundError("Check the parsed_structure and papers directories.")
    if output in (root, papers_dir):
        raise ValueError("--output must be separate from the input directories")
    if _running(output):
        raise RuntimeError("reference_output contains temporary files from an active or incomplete run.")
    move_legacy_reference_reports(output)
    reports = reference_reports_dir(output)
    tracked = [output / _BIBTEX, output / _STATS, *(reports / name for name in REFERENCE_AUXILIARY_REPORTS)]
    snapshot = {path: _signature(path) for path in tracked}
    baseline = json.loads((reports / _SUMMARY).read_text(encoding="utf-8"))
    records = baseline["papers"]
    group = None if unclassified else MANUAL_REFERENCES
    log = "[UNCLASSIFIED]" if unclassified else "[MANUAL]"
    selected = [
        id_ for id_, paper in records.items()
        if paper["status"] == "no_refs" and paper.get("no_ref_diagnosis", {}).get("group") == group
    ]
    if not selected:
        print(f"{log} No papers waiting in this group.")
        return baseline["summary"]
    directories = [root / id_ for id_ in selected]
    for directory in directories:
        if not directory.is_dir() or directory.resolve().parent != root:
            raise FileNotFoundError(f"Missing source paper: {directory}")
    print(f"{log} Retrying {len(selected)} papers", flush=True)

    with TemporaryDirectory(dir=output, prefix=".manual-retry-") as temporary:
        stage = Path(temporary)
        for group in PAPER_OUTPUT_GROUPS:
            (stage / group).mkdir()
        for group in NO_REF_GROUPS:
            (stage / PAPERS_WITHOUT_REF / group).mkdir()
        with (stage / _BIBTEX).open("w", encoding="utf-8", newline="\n") as refs, \
             (stage / _ERRORS).open("w", encoding="utf-8", newline="\n") as errors:
            _process_paper_dirs(
                directories, stage, refs, errors, root_dir=root, papers_dir=papers_dir,
                max_papers=None, statistics_path=None, verbose=verbose, error_limit=error_limit,
            )
        updates = json.loads((stage / _SUMMARY).read_text(encoding="utf-8"))["papers"]
        prepared = stage / "reports"
        prepared.mkdir()
        selected_ids = {publication_id(id_) for id_ in selected}
        count = _merge_jsonl(output / _BIBTEX, stage / _BIBTEX, prepared / _BIBTEX, selected_ids)
        _merge_jsonl(reports / _ERRORS, stage / _ERRORS, prepared / _ERRORS, selected_ids)
        report_papers = {**records, **updates}
        totals, no_refs = _summarize(report_papers, prepared / _ERRORS)
        if count != totals["references_after_dedup"]:
            raise ValueError("The merged BibTeX JSONL count disagrees with the processing summary.")
        with (prepared / _ERROR_ARRAY).open("w", encoding="utf-8", newline="\n") as stream:
            _write_reference_issue_array(prepared / _ERRORS, stream)
        (prepared / _SUMMARY).write_text(
            json.dumps({"summary": {**baseline["summary"], **totals}, "papers": report_papers},
                       ensure_ascii=False, indent=2), encoding="utf-8",
        )
        (prepared / _NO_REFS).write_text(json.dumps(no_refs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        old_stats = output / _STATS
        max_papers = json.loads(old_stats.read_text(encoding="utf-8")).get("max_papers") if old_stats.is_file() else None
        _write_reference_statistics(
            prepared / _STATS, totals, root_dir=root, papers_dir=papers_dir, max_papers=max_papers,
        )
        _publish(output, stage, records, updates, prepared, snapshot)
    for id_, paper in updates.items():
        print(f"{log} {id_} {paper['status']} references={paper['unique_references']}")
    recovered = sum(paper["status"] == "with_refs" for paper in updates.values())
    print(f"{log} Recovered {recovered}/{len(selected)} papers. Reports updated in {output}")
    return totals
