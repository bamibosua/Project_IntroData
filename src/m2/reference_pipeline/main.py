"""Extract references from merged.tex and papers/*.{bib,bbl}; output two files per paper.

Per-publication output:
    reference_output/papers_with_ref/<paper>/    for papers with at least one reference
    reference_output/papers_without_ref/         for papers with zero references
    ├── empty_merged_tex/<paper>/               all checked versions have empty TeX
    └── manual_references/<paper>/              hand-written bibliography evidence

Papers awaiting diagnosis are directly under papers_without_ref/.

Each paper folder contains references.bib and cite_map.json.
The output root receives bibtex.jsonl and reference_statistics.json.

Source precedence for each paper version:
    1. parsed_structure/<paper>/<version>/merged.tex
    2. matching .bib files in papers/<paper>/<version>/ (or supported layouts)
    3. matching .bbl files IN THAT SAME papers/ folder (fallback)

The existing parser, normalizer, deduplicator and BibTeX exporter are preserved.
No original .bib copies are produced.
"""
from __future__ import annotations

import argparse
import io
import json   # [MOI] Ghi cite_map.json và báo cáo JSON của tất cả bài báo.
import re
import shutil # [MOI] Xóa file/thư mục output cũ do pipeline trước tạo ra.
import sys
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TextIO

# [SỬA] Hỗ trợ chạy file trực tiếp và import qua package m2.reference_pipeline.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "m2.reference_pipeline"

from ..paths import PROJECT_ROOT as PROJECT_DIR


# [MOI] Tìm và đọc .bib gốc trong papers/ theo đúng arxiv_id và version.
from .extraction.citation_extractor import collect_version_citation_keys, find_included_reference_files
from .extraction.papers_bib_loader import (
    NOCITE_ALL_MAX_BYTES,
    NOCITE_ALL_MAX_ENTRIES,
    count_bib_entries_up_to,
    find_papers_bib_files,
    find_papers_bbl_files,
    parse_papers_bib_file,
)
from .extraction.reference_extractor import extract_bibitems
from .processing.reference_parser import parse_reference
from .processing.reference_normalizer import normalize_reference
from .processing.reference_quality import reference_field_issues
from .processing.reference_deduplicator import deduplicate_references, build_cite_map
from .exporting.reference_exporter import export_bibtex
from .extraction.reference_diagnostics import diagnose_no_references, merged_tex_path
from .exporting.reference_output_layout import (
    NO_REF_GROUPS, PAPER_OUTPUT_GROUPS, PAPERS_WITHOUT_REF, move_legacy_reference_reports,
    place_paper_output, reference_reports_dir,
)


# [SỬA] Sau khi chuyển vào src/m2, dữ liệu vẫn nằm ở thư mục Project_IntroData.
WORKSPACE_DIR = PROJECT_DIR.parent


def publication_id(arxiv_id: str) -> str:
    return re.sub(r"^(\d{4})-(\d{4,5})(.*)$", r"\1.\2\3", arxiv_id)


# [THÊM] Tỷ lệ phần trăm dùng chung cho báo cáo từng bài và toàn bộ lần chạy.
def _percentage(count: int, total: int) -> float | None:
    return round(100 * count / total, 2) if total else None


def _format_percentage(value: float | None) -> str:
    return f"{value:.2f}%" if value is not None else "N/A"


# [THÊM] Ghi số liệu của lần chạy hiện tại cho báo cáo Milestone 2.
def _write_reference_statistics(
    destination: Path,
    summary: dict,
    *,
    root_dir: Path,
    papers_dir: Path | None,
    max_papers: int | None,
) -> None:
    sources = {}
    for name, folder in (
        ("parsed_structure", root_dir), ("papers", papers_dir),
    ):
        source_path = None
        if folder is not None:
            source_path = (
                folder.relative_to(WORKSPACE_DIR).as_posix()
                if folder.is_relative_to(WORKSPACE_DIR) else str(folder)
            )
        sources[name] = {
            "path": source_path,
            "available": folder is not None and folder.is_dir(),
        }
    statistics = {
        "milestone": 2,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "max_papers": max_papers,
        "sources": sources,
        "relative_source_paths_start_at": "workspace_root",
        "summary": summary,
        "percentage_denominators": {
            "papers_with_refs_pct": "papers_total",
            "papers_without_refs_pct": "papers_total",
            "references_after_dedup_pct": "references_before_dedup",
            "references_removed_by_dedup_pct": "references_before_dedup",
        },
        "deduplication_scope": "within each citing paper, across its versions",
    }
    destination.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(statistics, ensure_ascii=False, indent=2) + "\n"
    temporary_path = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=destination.parent, delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(content)
        temporary_path.replace(destination)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


# [THÊM] Ghi lỗi theo từng file để một file hỏng không chặn các file dự phòng.
def _read_reference_files(
    paths: list[Path], reader: Callable[[Path], list[dict]],
    *, bbl_issues: list[dict[str, str]] | None = None,
) -> tuple[list[dict], list[str]]:
    refs: list[dict] = []
    errors: list[str] = []
    for path in paths:
        try:
            file_refs = reader(path)
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            errors.append(f"{path}: {message}")
            # [THÊM] Lưu lỗi chuyển đổi theo file .bbl cụ thể.
            if bbl_issues is not None:
                bbl_issues.append({"file": str(path), "code": "BBL_READ_ERROR", "note": message})
            continue
        if bbl_issues is not None and not file_refs:
            bbl_issues.append({
                "file": str(path),
                "code": "BBL_NO_REFERENCES",
                "note": "No reference entries could be extracted for BibTeX export.",
            })
        refs.extend(file_refs)
    return refs, errors


# [MOI] Dọn file output cũ, để mỗi folder paper chỉ giữ references.bib và cite_map.json.
def _remove_legacy_outputs(output_dir: Path, paper_output: Path) -> None:
    """Remove known old outputs, NEVER arbitrary files or original input data."""
    # Older versions copied raw BibTeX into each paper output.
    source_bib = paper_output / "source_bib"
    if source_bib.is_dir() and not source_bib.is_symlink():
        shutil.rmtree(source_bib)
    elif source_bib.is_symlink():
        source_bib.unlink()

    # Older pipeline variants may have produced these per-paper files.
    for filename in (
        "references.json", "references.csv", "citation_key_mapping.json",
    ):
        candidate = paper_output / filename
        if candidate.is_file() or candidate.is_symlink():
            candidate.unlink()


# [MOI] Dọn các báo cáo cũ; giữ JSON tổng hợp hiện tại ở thư mục output gốc.
def _remove_legacy_root_reports(output_dir: Path) -> None:
    """Remove only known root-level reports created by previous pipeline runs."""
    for filename in (
        "source_audit.csv", "source_summary.json", "cite_key.json",
        "cite_key_conflicts.json", "all_references.json",
        "all_references.csv", "all_references.bib",
        "all_citation_key_mappings.json",
    ):
        candidate = output_dir / filename
        if candidate.is_file() or candidate.is_symlink():
            candidate.unlink()


def _report_reference_issue(report: TextIO, issue: dict, *, show: bool) -> None:
    # Use the same record for the JSONL and terminal so the key matches its fields.
    report.write(json.dumps(issue, ensure_ascii=False) + "\n")
    if not show:
        return

    location = f"{issue['arxiv_id']} {issue['version']}"
    if issue["code"] == "FIELD_CHECK":
        location += f"/{issue.get('citation_key') or '?'}"
        labels = [f"missing_{field}" for field in issue["missing"]] + issue["suspicious"]
        description = " ".join(labels)
    else:
        description = issue["code"]
        if detail := issue.get("detail"):
            description += " " + " ".join(detail.split())[:200]
    print(f"[REF CHECK] {location} {description}")


def _write_reference_issue_array(source: Path, destination: TextIO) -> None:
    # Reuse the JSONL records to build a regular JSON array without loading the full report.
    destination.write("[")
    separator = "\n"
    with source.open(encoding="utf-8") as entries:
        for line in entries:
            destination.write(separator)
            destination.write("  " + line.rstrip("\n"))
            separator = ",\n"
    destination.write("\n]\n")


def process_dataset(
    root_dir: Path,
    output_dir: Path,
    papers_dir: Path | None = None,
    copy_source_bibs: bool = False,  # Kept only for backwards API compatibility.
    max_papers: int | None = None,
    *,
    statistics_path: Path | None = None,
    verbose: bool = False,
    error_limit: int | None = 0,
) -> dict[str, int]:
    root_dir = Path(root_dir).resolve()
    output_dir = Path(output_dir).resolve()
    if not root_dir.is_dir():
        raise FileNotFoundError(f"parsed_structure not found: {root_dir}")
    if papers_dir is not None:
        papers_dir = Path(papers_dir).resolve()
        if not papers_dir.is_dir():
            raise FileNotFoundError(f"papers directory not found: {papers_dir}")

    # [THÊM] Thư mục kết quả phải khác thư mục dữ liệu gốc khi chuyển nhóm.
    if output_dir in (root_dir, papers_dir):
        raise ValueError("--output must be separate from the input directories")

    # The two-file output policy takes precedence over the old copying option.
    if copy_source_bibs:
        print("[INFO] Ignoring copy_source_bibs=True: output keeps only two files per paper.")

    paper_dirs = sorted(p for p in root_dir.iterdir() if p.is_dir())
    if max_papers is not None:
        if max_papers < 1:
            raise ValueError("max_papers must be a positive integer")
        paper_dirs = paper_dirs[:max_papers]

    # [THÊM] Luôn tạo cả hai nhóm, kể cả khi một nhóm không có paper.
    for group in PAPER_OUTPUT_GROUPS:
        (output_dir / group).mkdir(parents=True, exist_ok=True)
    # [THÊM] Luôn tạo hai thư mục phân loại kết quả 0 reference.
    for group in NO_REF_GROUPS:
        (output_dir / PAPERS_WITHOUT_REF / group).mkdir(parents=True, exist_ok=True)
    _remove_legacy_root_reports(output_dir)
    move_legacy_reference_reports(output_dir)
    reports_dir = reference_reports_dir(output_dir)
    reports_dir.mkdir(parents=True, exist_ok=True)
    root_statistics = output_dir / "reference_statistics.json"

    # [THÊM] Ghi dần vào file tạm và chỉ công bố JSONL khi cả lượt chạy hoàn tất.
    jsonl_path = output_dir / "bibtex.jsonl"
    field_error_path = reports_dir / "reference_field_errors.jsonl"
    field_error_json_path = field_error_path.with_suffix(".json")
    temporary_path = None
    temporary_error_path = None
    temporary_error_json_path = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=output_dir,
            prefix=".bibtex-", suffix=".tmp", delete=False,
        ) as jsonl, NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=output_dir,
            prefix=".reference-field-errors-", suffix=".tmp", delete=False,
        ) as field_errors:
            temporary_path = Path(jsonl.name)
            temporary_error_path = Path(field_errors.name)
            summary = _process_paper_dirs(
                paper_dirs, output_dir, jsonl, field_errors, root_dir=root_dir, papers_dir=papers_dir,
                max_papers=max_papers, statistics_path=root_statistics, verbose=verbose,
                error_limit=error_limit, reports_dir=reports_dir,
            )
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=output_dir,
            prefix=".reference-field-errors-", suffix=".json.tmp", delete=False,
        ) as field_errors_json:
            temporary_error_json_path = Path(field_errors_json.name)
            _write_reference_issue_array(temporary_error_path, field_errors_json)
        temporary_path.replace(jsonl_path)
        temporary_error_path.replace(field_error_path)
        temporary_error_json_path.replace(field_error_json_path)
        if statistics_path is not None and statistics_path.resolve() != root_statistics:
            statistics_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root_statistics, statistics_path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        if temporary_error_path is not None:
            temporary_error_path.unlink(missing_ok=True)
        if temporary_error_json_path is not None:
            temporary_error_json_path.unlink(missing_ok=True)
    print("[BIBTEX JSONL]", jsonl_path)
    return summary


def _process_one_paper_dir(
    paper_dir: Path,
    output_dir: Path,
    jsonl: TextIO,
    field_errors: TextIO,
    *,
    papers_dir: Path | None,
    verbose: bool = False,
    show_issues: bool = False,
) -> dict:
    """Process one parsed publication directory and export its two per-paper files."""
    paper = paper_dir.name
    version_references: dict[str, list[dict]] = {}
    version_report: dict[str, dict] = {}
    paper_bib_seen = 0
    paper_bib_skipped = 0
    paper_field_issue_counts: Counter[str] = Counter()
    paper_reference_issue_counts: Counter[str] = Counter()
    paper_bbl_issue_counts: Counter[str] = Counter()
    versions_total = 0
    versions_from_papers = 0
    versions_from_papers_bbl = 0
    versions_with_no_refs = 0

    for version_dir in sorted(p for p in paper_dir.iterdir() if p.is_dir()):
        version = version_dir.name
        tex_path = merged_tex_path(version_dir)
        source = "none"
        errors: list[str] = []
        bbl_issues: list[dict[str, str]] = []
        versions_total += 1
        source_checks = {
            "parsed_structure": "missing_merged_tex",
            "papers_bib": "not_configured" if papers_dir is None else "not_checked",
            "papers_bbl": "not_configured" if papers_dir is None else "not_checked",
        }
        has_merged_tex = tex_path.is_file()
        normalized: list[dict] = []
        extracted_count = 0
        bbl_parse_errors: dict[str, list[str]] = {}

        def try_normalize(raw_refs: list[dict], source_label: str) -> list[dict]:
            """Parse per source. A failed source does not prevent trying .bbl."""
            nonlocal extracted_count
            extracted_count += len(raw_refs)
            result: list[dict] = []
            for ref in raw_refs:
                try:
                    parsed = parse_reference(ref, previous_reference=result[-1] if result else None)
                    result.append(normalize_reference(parsed))
                except Exception as exc:
                    msg = f"{type(exc).__name__}: {exc}"
                    errors.append(f"{source_label}/parse_reference: {msg}")
                    filename = ref.get("source_file")
                    if source_label == "papers/.bbl" and filename:
                        bbl_parse_errors.setdefault(str(filename), []).append(msg)
            return result

        # 1) Existing merged.tex extractor. If no parsed refs, try papers/.
        if has_merged_tex:
            try:
                raw = extract_bibitems(tex_path)
                normalized = try_normalize(raw, "merged.tex")
                source_checks["parsed_structure"] = (
                    "references_found" if normalized else
                    "parse_failed" if raw else "no_references"
                )
                if normalized:
                    source = "merged.tex"
            except Exception as exc:
                source_checks["parsed_structure"] = "read_error"
                errors.append(f"{tex_path}: {type(exc).__name__}: {exc}")

        # A bibliography explicitly included from another source file belongs to this version.
        if not normalized and has_merged_tex and papers_dir is not None:
            try:
                includes = find_included_reference_files(tex_path, papers_dir, paper, version)
                if includes:
                    raw, read_errors = _read_reference_files(includes, extract_bibitems)
                    errors.extend(read_errors)
                    normalized = try_normalize(raw, "papers/include")
                    source_checks["papers_include"] = (
                        "references_found" if normalized else "read_error" if read_errors else "no_references"
                    )
                    if normalized:
                        source = "papers/include"
            except OSError as exc:
                source_checks["papers_include"] = "read_error"
                errors.append(f"papers/include: {type(exc).__name__}: {exc}")

        bib_stats = {"entries_seen": 0, "entries_kept": 0, "entries_skipped_uncited": 0, "entries_malformed": 0}
        bib_filter_mode = None

        # 2) Existing original .bib extractor, filtered by \cite keys from TeX.
        if not normalized and papers_dir is not None:
            try:
                bib_paths = find_papers_bib_files(papers_dir, paper, version)
                if not bib_paths:
                    source_checks["papers_bib"] = "no_bib_files"
                else:
                    cited_keys, nocite_all, _used_fallback = collect_version_citation_keys(
                        version_dir, papers_dir, paper, version,
                    )
                    active_keys: set[str] | None
                    if nocite_all:
                        total_bytes = sum(p.stat().st_size for p in bib_paths if p.is_file())
                        if (
                            total_bytes <= NOCITE_ALL_MAX_BYTES
                            and count_bib_entries_up_to(bib_paths, NOCITE_ALL_MAX_ENTRIES) <= NOCITE_ALL_MAX_ENTRIES
                        ):
                            active_keys = None
                            bib_filter_mode = "nocite_all"
                        else:
                            active_keys = cited_keys
                            bib_filter_mode = "nocite_all_skipped_large_bib"
                            errors.append(
                                f"NOCITE_ALL_SKIPPED_LARGE_BIB: {total_bytes} bytes exceeds safety limit; "
                                f"kept explicit cite keys ({len(cited_keys)})"
                            )
                    else:
                        active_keys = cited_keys
                        bib_filter_mode = "cited_only"

                    if active_keys is not None and not active_keys:
                        raw = []
                        read_errors = []
                        source_checks["papers_bib"] = "no_cited_keys_in_tex"
                    else:
                        raw, read_errors = _read_reference_files(
                            bib_paths,
                            lambda p: parse_papers_bib_file(p, citation_keys=active_keys, stats=bib_stats),
                        )
                        errors.extend(read_errors)
                        if bib_stats["entries_malformed"]:
                            errors.append(f"papers/.bib: {bib_stats['entries_malformed']} malformed cited entries")
                        normalized = try_normalize(raw, "papers/.bib")
                        if normalized:
                            source_checks["papers_bib"] = "references_found"
                        elif read_errors:
                            source_checks["papers_bib"] = "read_error"
                        elif raw:
                            source_checks["papers_bib"] = "parse_failed"
                        elif active_keys is not None and bib_stats["entries_seen"] > 0:
                            source_checks["papers_bib"] = "cited_keys_not_found"
                        else:
                            source_checks["papers_bib"] = "no_references"
                        if normalized:
                            source = "papers/.bib"
                            versions_from_papers += 1
            except Exception as exc:
                source_checks["papers_bib"] = "read_error"
                errors.append(f"papers/.bib: {type(exc).__name__}: {exc}")

        paper_bib_seen += bib_stats["entries_seen"]
        paper_bib_skipped += bib_stats["entries_skipped_uncited"]

        # 3) FALLBACK: .bbl files in papers/ for this paper/version.
        if not normalized and papers_dir is not None:
            try:
                bbl_paths = find_papers_bbl_files(papers_dir, paper, version)
                raw, read_errors = _read_reference_files(
                    bbl_paths, extract_bibitems, bbl_issues=bbl_issues,
                )
                errors.extend(read_errors)
                normalized = try_normalize(raw, "papers/.bbl")
                source_checks["papers_bbl"] = (
                    "references_found" if normalized else
                    "read_error" if read_errors else
                    "parse_failed" if raw else
                    "no_references" if bbl_paths else "no_bbl_files"
                )
                if normalized:
                    source = "papers/.bbl"
                    versions_from_papers_bbl += 1
            except Exception as exc:
                source_checks["papers_bbl"] = "read_error"
                errors.append(f"papers/.bbl: {type(exc).__name__}: {exc}")

        if bbl_parse_errors:
            successful_files = {ref.get("source_file") for ref in normalized}
            for filename, failures in bbl_parse_errors.items():
                if filename not in successful_files:
                    bbl_issues.append({
                        "file": filename,
                        "code": "BBL_PARSE_FAILED",
                        "note": f"All {len(failures)} candidate entries failed. "
                                f"First error: {failures[0]}",
                    })

        issue_location = {"arxiv_id": publication_id(paper), "version": version, "source": source}
        for ref in normalized:
            checks = reference_field_issues(ref)
            if not any(checks.values()):
                continue
            _report_reference_issue(field_errors, {
                **issue_location, "code": "FIELD_CHECK",
                "citation_key": ref.get("citation_key"), "file": ref.get("source_file"),
                "source_excerpt": " ".join((ref.get("raw_content") or "").split())[:250],
                **checks,
            }, show=show_issues)
            for field in checks["missing"]:
                paper_field_issue_counts[f"missing_{field}"] += 1
            paper_field_issue_counts.update(checks["suspicious"])

        version_references[version] = normalized
        if not normalized:
            versions_with_no_refs += 1
        version_report[version] = {
            "reference_count": len(normalized),
            "source": source,
            "has_merged_tex": has_merged_tex,
            "source_checks": source_checks,
            "bib_filter_mode": bib_filter_mode,
            "bib_entries_seen": bib_stats["entries_seen"],
            "bib_entries_skipped_uncited": bib_stats["entries_skipped_uncited"],
            "errors": errors,
        }
        if bbl_issues:
            version_report[version]["bbl_conversion_issues"] = bbl_issues
            for entry in bbl_issues:
                paper_bbl_issue_counts[entry["code"]] += 1
                if verbose:
                    print(f"[BBL ERROR] {publication_id(paper)}/{version} {entry['code']}: {entry['file']}: {entry['note']}")
        if not normalized:
            if extracted_count:
                issue = "REFERENCE_PARSE_FAILED"
            elif "read_error" in source_checks.values():
                issue = "REFERENCE_SOURCE_READ_ERROR"
            elif "not_configured" in source_checks.values():
                issue = "REFERENCE_SOURCE_CHECK_INCOMPLETE"
            else:
                issue = "NO_REFERENCES_IN_ALL_SOURCES"
            paper_reference_issue_counts[issue] += 1
            version_report[version]["reference_issue"] = issue
            version_report[version]["note"] = "No references were extracted from the checked sources."
            if has_merged_tex or any(
                state not in {"not_configured", "not_checked", "no_bib_files", "no_bbl_files"}
                for name, state in source_checks.items() if name != "parsed_structure"
            ):
                _report_reference_issue(field_errors, {
                    **issue_location, "code": issue, "source_checks": source_checks,
                }, show=show_issues)
                paper_field_issue_counts[issue] += 1
        for error in errors:
            code = "BIB_LIMIT" if error.startswith("NOCITE_ALL_SKIPPED_LARGE_BIB") else "SOURCE_ERROR"
            _report_reference_issue(field_errors, {
                **issue_location, "code": code, "detail": error,
            }, show=show_issues)
            paper_field_issue_counts[code] += 1

    pub_id = publication_id(paper)
    dedup_issues: list[dict] = []
    try:
        unique_refs, key_mapping = deduplicate_references(
            version_references, audit_issues=dedup_issues,
        )
        cite_map, ambiguous = build_cite_map(key_mapping)
    except Exception as exc:
        print(f"[DEDUP ERROR] {pub_id} {type(exc).__name__}: {exc}", flush=True)
        raise

    for ref in unique_refs:
        ref["source_arxiv_id"] = paper

    no_ref_diagnosis = diagnose_no_references(paper_dir) if not unique_refs else None
    paper_output = place_paper_output(
        output_dir, paper, has_references=bool(unique_refs),
        no_ref_group=no_ref_diagnosis["group"] if no_ref_diagnosis else None,
    )
    _remove_legacy_outputs(output_dir, paper_output)
    export_bibtex(unique_refs, paper_output / "references.bib", jsonl=jsonl, paper_id=pub_id)
    (paper_output / "cite_map.json").write_text(
        json.dumps({pub_id: cite_map}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    raw_count = sum(map(len, version_references.values()))
    unique_count = len(unique_refs)
    removed_count = raw_count - unique_count
    paper_report = {
        "status": "with_refs" if unique_refs else "no_refs",
        "versions": version_report,
        "raw_references": raw_count,
        "unique_references": unique_count,
        "deduplicated_count": removed_count,
        "dedup_reduction_pct": _percentage(removed_count, raw_count),
        "bib_entries_seen": paper_bib_seen,
        "bib_entries_skipped_uncited": paper_bib_skipped,
        "citation_key_replacements": len(cite_map),
        "ambiguous_citation_keys": ambiguous,
        "dedup_issues": dedup_issues,
        "output_dir": paper_output.relative_to(output_dir).as_posix(),
        "output_files": ["references.bib", "cite_map.json"],
    }
    if no_ref_diagnosis is not None:
        paper_report["no_ref_diagnosis"] = no_ref_diagnosis

    return {
        "paper": paper,
        "pub_id": pub_id,
        "paper_report": paper_report,
        "cite_map": cite_map,
        "paper_output": paper_output,
        "has_refs": bool(unique_refs),
        "versions_total": versions_total,
        "versions_from_papers": versions_from_papers,
        "versions_from_papers_bbl": versions_from_papers_bbl,
        "versions_with_no_refs": versions_with_no_refs,
        "raw_count": raw_count,
        "unique_count": unique_count,
        "paper_bib_seen": paper_bib_seen,
        "paper_bib_skipped": paper_bib_skipped,
        "dedup_issues": dedup_issues,
        "paper_field_issue_counts": paper_field_issue_counts,
        "reference_issue_counts": paper_reference_issue_counts,
        "bbl_issue_counts": paper_bbl_issue_counts,
        "no_ref_group": (no_ref_diagnosis["group"] or "unclassified") if no_ref_diagnosis is not None else None,
    }


def process_single_paper(
    paper_dir: Path,
    output_dir: Path,
    *,
    papers_dir: Path | None = None,
) -> dict:
    """Fast single-paper entry point for `run_m2.py`: skips per-paper summary/report files."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    jsonl_buf = io.StringIO()
    err_buf = io.StringIO()
    res = _process_one_paper_dir(
        Path(paper_dir), output_dir, jsonl_buf, err_buf,
        papers_dir=Path(papers_dir) if papers_dir is not None else None,
        verbose=False, show_issues=False,
    )
    return {
        "paper_report": res["paper_report"],
        "bibtex": jsonl_buf.getvalue(),
        "reference_errors": err_buf.getvalue().encode("utf-8"),
        "cite_map": {k: v for k, v in res["cite_map"].items() if k != v},
        "paper_output": res["paper_output"],
    }


def _process_paper_dirs(
    paper_dirs: list[Path],
    output_dir: Path,
    jsonl: TextIO,
    field_errors: TextIO,
    *,
    root_dir: Path,
    papers_dir: Path | None,
    max_papers: int | None,
    statistics_path: Path | None,
    verbose: bool = False,
    error_limit: int | None = 0,
    reports_dir: Path | None = None,
) -> dict[str, int]:
    reports_dir = output_dir if reports_dir is None else reports_dir
    count_with_refs = 0
    total_versions = 0
    versions_from_papers = 0
    versions_from_papers_bbl = 0
    no_ref_paper_ids: list[str] = []
    no_ref_group_counts: Counter[str] = Counter()
    versions_with_no_refs = 0
    report_papers: dict[str, dict] = {}
    total_raw_references = 0
    total_unique_references = 0
    total_bib_entries_seen = 0
    total_bib_entries_skipped_uncited = 0
    dedup_issue_counts: Counter[str] = Counter()
    papers_with_dedup_issues = 0
    reference_issue_counts: Counter[str] = Counter()
    bbl_issue_counts: Counter[str] = Counter()
    papers_total = len(paper_dirs)
    checked_papers_with_issues = 0
    field_issue_counts: Counter[str] = Counter()

    for paper_index, paper_dir in enumerate(paper_dirs, start=1):
        show_issues = verbose or error_limit is None or checked_papers_with_issues < error_limit
        res = _process_one_paper_dir(
            paper_dir, output_dir, jsonl, field_errors,
            papers_dir=papers_dir, verbose=verbose, show_issues=show_issues,
        )
        paper = res["paper"]
        pub_id = res["pub_id"]
        total_versions += res["versions_total"]
        versions_from_papers += res["versions_from_papers"]
        versions_from_papers_bbl += res["versions_from_papers_bbl"]
        versions_with_no_refs += res["versions_with_no_refs"]
        total_bib_entries_seen += res["paper_bib_seen"]
        total_bib_entries_skipped_uncited += res["paper_bib_skipped"]
        reference_issue_counts.update(res["reference_issue_counts"])
        bbl_issue_counts.update(res["bbl_issue_counts"])
        if res["paper_field_issue_counts"]:
            checked_papers_with_issues += 1
            field_issue_counts.update(res["paper_field_issue_counts"])
        if res["dedup_issues"]:
            papers_with_dedup_issues += 1
        for issue in res["dedup_issues"]:
            dedup_issue_counts[issue["code"]] += 1
            if verbose:
                print(f"[DEDUP {issue['level']}] {pub_id}: {issue['code']}")
        total_raw_references += res["raw_count"]
        total_unique_references += res["unique_count"]
        if res["has_refs"]:
            count_with_refs += 1
        else:
            no_ref_paper_ids.append(paper)
        if res["no_ref_group"] is not None:
            no_ref_group_counts[res["no_ref_group"]] += 1
        report_papers[paper] = res["paper_report"]
        if verbose:
            print(
                f"[REF] {paper}: {res['raw_count']} raw -> {res['unique_count']} unique "
                f"(skipped {res['paper_bib_skipped']:,} uncited .bib, issues={len(res['dedup_issues'])})"
            )
        elif paper_index % 50 == 0 or paper_index == papers_total:
            print(
                f"[REF] {paper_index}/{papers_total} papers | with_refs={count_with_refs} | "
                f"raw={total_raw_references:,} -> unique={total_unique_references:,} | "
                f"uncited_bib_skipped={total_bib_entries_skipped_uncited:,} | "
                f"dedup_issues={papers_with_dedup_issues}",
                flush=True,
            )

    # [THÊM] Tính tỷ lệ trên tổng số bài và tổng số ref trước dedup của lần chạy.
    papers_total = len(paper_dirs)
    papers_without_refs = papers_total - count_with_refs
    total_removed_references = total_raw_references - total_unique_references
    papers_with_refs_pct = _percentage(count_with_refs, papers_total)
    papers_without_refs_pct = _percentage(papers_without_refs, papers_total)
    references_after_dedup_pct = _percentage(total_unique_references, total_raw_references)
    references_removed_by_dedup_pct = _percentage(total_removed_references, total_raw_references)

    # [MOI - JSON] Tạo bảng thống kê tổng quan từ các bộ đếm.
    summary = {
        "papers_total": papers_total,  # Số thư mục bài báo đã xử lý.
        "papers_with_refs": count_with_refs,  # Bài có ít nhất 1 unique ref.
        "papers_without_refs": papers_without_refs,  # Không extract được ref.
        "versions_total": total_versions,  # Số version đã duyệt.
        "versions_recovered_from_papers_bib": versions_from_papers,  # .bib
        "versions_recovered_from_papers_bbl": versions_from_papers_bbl,  # [NEW] .bbl
        "versions_without_refs": versions_with_no_refs,  # Không parse được ref.
        "bib_entries_seen": total_bib_entries_seen,
        "bib_entries_skipped_uncited": total_bib_entries_skipped_uncited,
    }
    # [MOI - JSON] Ghép summary và kết quả từng bài thành một JSON.
    report = {
        "summary": {
            **summary,
            "references_before_dedup": total_raw_references,  # Tổng refs raw.
            "references_after_dedup": total_unique_references,  # Tổng refs unique.
            "references_removed_by_dedup": total_removed_references,  # Số refs bị gộp.
            # [THÊM] Lưu tỷ lệ để đối chiếu với bản in trên terminal.
            "papers_with_refs_pct": papers_with_refs_pct,
            "papers_without_refs_pct": papers_without_refs_pct,
            "references_after_dedup_pct": references_after_dedup_pct,
            "references_removed_by_dedup_pct": references_removed_by_dedup_pct,
            # [THÊM] Tổng hợp audit cho toàn bộ lần chạy.
            "papers_with_dedup_issues": papers_with_dedup_issues,
            "dedup_issue_counts": dict(sorted(dedup_issue_counts.items())),
            "papers_with_field_or_source_issues": checked_papers_with_issues,
            "field_or_source_issue_counts": dict(field_issue_counts.most_common()),
            "reference_issue_counts": dict(sorted(reference_issue_counts.items())),  # [THÊM]
            "bbl_conversion_issue_counts": dict(sorted(bbl_issue_counts.items())),
            "papers_without_refs_by_group": dict(sorted(no_ref_group_counts.items())),  # [THÊM]
        },
        "papers": report_papers,
    }
    # [MOI - JSON] Chỉ tạo 1 file thống kê CHUNG tại root reference_output/.
    # Trong từng thư mục bài vẫn chỉ có references.bib và cite_map.json.
    report_path = reports_dir / "reference_processing_summary.json"  # Đường dẫn file báo cáo.
    # [MOI - JSON] Ghi JSON: UTF-8, giữ Unicode, thụt lề 2 spaces.
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    # [NEW] Reusable ID list for export_papers_without_ref.py (same JSON array format).
    no_ref_path = reports_dir / "no_reference_paper_ids.json"
    no_ref_path.write_text(json.dumps(no_ref_paper_ids, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    # [THÊM] File thống kê dùng cùng dữ liệu với báo cáo của lần chạy này.
    if statistics_path is not None:
        _write_reference_statistics(
            statistics_path, report["summary"], root_dir=root_dir,
            papers_dir=papers_dir, max_papers=max_papers,
        )
        print("[REF STATISTICS]", statistics_path.resolve())
    # [THÊM] In tổng số ref theo bài, với mẫu số ghi rõ cho từng tỷ lệ.
    print(
        "[REF SUMMARY]\n"
        f"  Papers with references: {count_with_refs:,}/{papers_total:,} "
        f"({_format_percentage(papers_with_refs_pct)})\n"
        f"  Papers with 0 references: {papers_without_refs:,}/{papers_total:,} "
        f"({_format_percentage(papers_without_refs_pct)})\n"
        f"  References before dedup: {total_raw_references:,}\n"
        f"  References after dedup (sum per paper): {total_unique_references:,} "
        f"({_format_percentage(references_after_dedup_pct)} of before dedup)\n"
        f"  References removed by dedup: {total_removed_references:,} "
        f"({_format_percentage(references_removed_by_dedup_pct)} of before dedup)\n"
        f"  Uncited .bib entries skipped: {total_bib_entries_skipped_uncited:,} "
        f"(of {total_bib_entries_seen:,} seen)\n"
        f"  Papers with dedup issues: {papers_with_dedup_issues:,}"
    )
    if verbose or error_limit != 0:
        print(
            f"[REF CHECK SUMMARY] {checked_papers_with_issues:,}/{papers_total:,} papers to review | "
            + " ".join(f"{code}={count:,}" for code, count in field_issue_counts.most_common())
        )
    return summary


if __name__ == "__main__":
    # [SỬA] Đọc parsed_structure và papers từ thư mục gốc của repo.
    default_root = PROJECT_DIR / "data" / "milestone2" / "parsed_structure"
    # Support both the direct layout and the older nested archive layout.
    nested_root = default_root / "parsed_structure"
    if nested_root.is_dir():
        default_root = nested_root
    default_papers = PROJECT_DIR / "data" / "milestone1" / "papers"
    default_output = PROJECT_DIR / "data" / "milestone2" / "reference_output"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=default_root)
    parser.add_argument("--output", type=Path, default=default_output)
    # [SỬA] All .bib and .bbl files are located in papers/.
    parser.add_argument("--papers-dir", type=Path, default=default_papers if default_papers.is_dir() else None,
                        help="Folder containing original .bib and .bbl files")
    # [MOI] Giới hạn số bài để test; mặc định xử lý tất cả.
    parser.add_argument("--max-papers", type=int, default=None, help="Process N papers for testing")
    retry = parser.add_mutually_exclusive_group()
    retry.add_argument("--manual-only", action="store_true",
                       help="Retry papers classified as manual references in the existing output")
    retry.add_argument("--unclassified-only", action="store_true",
                       help="Retry unclassified papers from the existing reference output")
    parser.add_argument("--verbose", action="store_true", help="Print per-paper details")
    parser.add_argument("--error-limit", type=int, default=0,
                        help="Show checks for the first N affected papers (default: 0)")
    # Accept previous command-line option without copying any files.
    parser.add_argument("--no-copy-source-bibs", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.error_limit is not None and args.error_limit < 0:
        parser.error("--error-limit must be non-negative")
    # [THÊM] Chỉ lần chạy toàn bộ corpus của dự án cập nhật JSON trong Jupyter Book.
    output_dir = Path(args.output)
    # [THEM] Reuse the previous classification while preserving the rest of the corpus.
    if args.manual_only or args.unclassified_only:
        if args.max_papers is not None:
            parser.error("A retry uses the saved list and cannot be combined with --max-papers")
        from .manual_retry import retry_manual_references

        retry_manual_references(
            args.root, output_dir, args.papers_dir, verbose=args.verbose, error_limit=args.error_limit,
            unclassified=args.unclassified_only,
        )
        raise SystemExit(0)
    report_dir = WORKSPACE_DIR / "Report_Intro_Data"
    statistics_path = output_dir / "reference_statistics.json"
    if args.max_papers is None and args.root.resolve() == default_root.resolve() and report_dir.is_dir():
        statistics_path = report_dir / "milestone2" / "reference_statistics.json"
    process_dataset(
        root_dir=args.root,
        output_dir=output_dir,
        papers_dir=args.papers_dir,
        max_papers=args.max_papers,
        statistics_path=statistics_path,
        verbose=args.verbose,
        error_limit=args.error_limit,
    )
