"""Statistics aggregation and CSV export for parsed LaTeX publications."""
from __future__ import annotations

import csv
import io
from pathlib import Path

from .artifacts import _write_atomic
from .models import status_reasons_from_diagnostics

VERSION_STATS_COLUMNS = (
    "publication_key",
    "version",
    "status",
    "status_reasons",
    "root_resolution",
    "unique_source_files",
    "file_instances",
    "heading_count",
    "body_segment_count",
    "bibliography_region_count",
    "merged_characters",
    "artifact_bytes",
    "parse_seconds",
    "reused",
)
_ROOT_RESOLUTION_DIAGNOSTICS = (
    "resolved_root_by_readme",
    "resolved_root_by_metadata",
    "filtered_auxiliary_root",
    "conditional_documentclass",
)


def root_resolution_method(record: dict) -> str:
    """Classify how the compilation root was determined for a parsed version."""
    if record.get("status") == "empty":
        return "none_empty"
    if record.get("root_file") is None:
        return "unresolved"
    diag_codes = {
        d.get("code")
        for d in record.get("diagnostics", [])
        if isinstance(d, dict) and d.get("code")
    }
    for code in _ROOT_RESOLUTION_DIAGNOSTICS:
        if code in diag_codes:
            return code
    return "direct"


def unique_source_file_count(record: dict) -> int:
    """Return the number of unique source files in the version's compilation path."""
    metrics = record.get("metrics") or {}
    val = metrics.get("unique_source_files")
    if isinstance(val, int):
        return val
    return len({
        item["source_file"]
        for item in record.get("compilation_path", [])
        if isinstance(item, dict) and item.get("source_file")
    })


def build_version_stat_row(
    publication: str,
    version: int,
    record: dict,
    artifact_bytes: int,
    reused: bool,
) -> dict:
    """Build one flat row for version_stats.csv."""
    reasons = record.get("status_reasons")
    if not isinstance(reasons, list):
        reasons = status_reasons_from_diagnostics(record.get("status", ""), record.get("diagnostics", []))
    nodes = record.get("nodes", [])
    smap = record.get("source_map", [])
    metrics = record.get("metrics") or {}
    return {
        "publication_key": publication,
        "version": int(version),
        "status": record.get("status", ""),
        "status_reasons": ";".join(str(r) for r in reasons),
        "root_resolution": root_resolution_method(record),
        "unique_source_files": unique_source_file_count(record),
        "file_instances": len(record.get("compilation_path", [])),
        "heading_count": sum(1 for n in nodes if n.get("kind") == "heading"),
        "body_segment_count": len(record.get("body_segments", [])),
        "bibliography_region_count": len(record.get("bibliography_regions", [])),
        "merged_characters": smap[-1]["merged_span"][1] if smap else 0,
        "artifact_bytes": int(artifact_bytes),
        "parse_seconds": round(float(metrics.get("parse_seconds", 0.0)), 6),
        "reused": bool(reused),
    }


def compute_publication_coverage_counts(
    pub_statuses: dict[str, list[str]],
    no_versions_count: int,
) -> dict[str, int]:
    """Aggregate per-publication version coverage categories."""
    counts = {
        "all_ok": 0,
        "partial_or_mixed": 0,
        "all_empty": 0,
        "all_failed": 0,
        "no_versions": int(no_versions_count),
    }
    for statuses in pub_statuses.values():
        if not statuses:
            continue
        status_set = set(statuses)
        if status_set == {"ok"}:
            counts["all_ok"] += 1
        elif status_set == {"empty"}:
            counts["all_empty"] += 1
        elif status_set == {"failed"}:
            counts["all_failed"] += 1
        else:
            counts["partial_or_mixed"] += 1
    return counts


def write_version_stats_csv(path: Path, rows: list[dict]) -> None:
    """Atomically write sorted per-version metrics to CSV."""
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=VERSION_STATS_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for row in sorted(rows, key=lambda r: (str(r["publication_key"]), int(r["version"]))):
        writer.writerow({col: row.get(col, "") for col in VERSION_STATS_COLUMNS})
    _write_atomic(path, buf.getvalue().encode("utf-8"))

