"""Extract references from merged.tex and papers/*.bib; export only two files per paper.

Per-publication output:
    reference_output/<paper>/references.bib  (deduplicated)
    reference_output/<paper>/cite_map.json   (citation-key remapping; empty if none)

Source precedence for each paper version:
    1. parsed_structure/<paper>/<version>/merged.tex
    2. matching .bib files in papers/<paper>/<version>/ (or supported layouts)
    3. optional .bib/.bbl in --bbl-dir

The existing parser, normalizer, deduplicator and BibTeX exporter are preserved.
No original .bib copies are produced. One root-level JSON run report is created.
"""
from __future__ import annotations

import argparse
import json   # [MOI] Ghi cite_map.json và báo cáo JSON của tất cả bài báo.
import re
import shutil # [MOI] Xóa file/thư mục output cũ do pipeline trước tạo ra.
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

# [MOI] Tìm và đọc .bib gốc trong papers/ theo đúng arxiv_id và version.
from papers_bib_loader import find_papers_bib_files, parse_papers_bib_file
from reference_extractor import extract_bibitems
from reference_parser import parse_reference
from reference_normalizer import normalize_reference
from reference_deduplicator import deduplicate_references, build_cite_map
from reference_exporter import export_bibtex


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
    bbl_dir: Path | None,
    max_papers: int | None,
) -> None:
    workspace = Path(__file__).resolve().parents[2]
    sources = {}
    for name, folder in (
        ("parsed_structure", root_dir), ("papers", papers_dir), ("bbl", bbl_dir),
    ):
        source_path = None
        if folder is not None:
            source_path = (
                folder.relative_to(workspace).as_posix()
                if folder.is_relative_to(workspace) else str(folder)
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


# [SỬA] Trả về trạng thái kiểm tra bbl, kể cả khi không trích xuất được ref.
def _load_optional_bbl(
    bbl_dir: Path, paper: str, version: str,
    *, bbl_issues: list[dict[str, str]] | None = None,
) -> tuple[list[dict], str, list[str]]:
    """Use the optional historical bbl/ directory only as a fallback."""
    if not bbl_dir.is_dir():
        return [], "missing_bbl_directory", []
    paper_dir = bbl_dir / paper
    if not paper_dir.is_dir():
        return [], "missing_paper_directory", []
    version_dir = paper_dir / version
    candidates = ([version_dir] if version_dir.is_dir() else []) + [paper_dir]
    checked_files = False
    errors: list[str] = []
    for folder in candidates:
        for pattern, reader in (("*.bib", parse_papers_bib_file), ("*.bbl", extract_bibitems)):
            paths = sorted(path for path in folder.glob(pattern) if path.is_file())
            if not paths:
                continue
            checked_files = True
            # [SỬA] Chỉ báo lỗi chuyển đổi cho file .bbl đã thực sự được đọc.
            refs, read_errors = _read_reference_files(
                paths, reader, bbl_issues=bbl_issues if pattern == "*.bbl" else None,
            )
            errors.extend(read_errors)
            if refs:
                return refs, "references_found", errors
    if errors:
        return [], "read_error", errors
    return [], ("no_references" if checked_files else "no_bib_or_bbl_files"), []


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


def process_dataset(
    root_dir: Path,
    output_dir: Path,
    bbl_dir: Path | None = None,
    papers_dir: Path | None = None,
    copy_source_bibs: bool = False,  # Kept only for backwards API compatibility.
    max_papers: int | None = None,
    *,
    statistics_path: Path | None = None,
) -> dict[str, int]:
    root_dir = Path(root_dir).resolve()
    output_dir = Path(output_dir).resolve()
    if not root_dir.is_dir():
        raise FileNotFoundError(f"parsed_structure not found: {root_dir}")
    if papers_dir is not None:
        papers_dir = Path(papers_dir).resolve()
        if not papers_dir.is_dir():
            raise FileNotFoundError(f"papers directory not found: {papers_dir}")
    if bbl_dir is not None:
        bbl_dir = Path(bbl_dir).resolve()
        if not bbl_dir.is_dir():
            print(f"[WARNING] optional --bbl-dir not found: {bbl_dir}")

    # The two-file output policy takes precedence over the old copying option.
    if copy_source_bibs:
        print("[INFO] Ignoring copy_source_bibs=True: output keeps only two files per paper.")

    paper_dirs = sorted(p for p in root_dir.iterdir() if p.is_dir())
    if max_papers is not None:
        if max_papers < 1:
            raise ValueError("max_papers must be a positive integer")
        paper_dirs = paper_dirs[:max_papers]

    output_dir.mkdir(parents=True, exist_ok=True)
    _remove_legacy_root_reports(output_dir)

    # [MOI - JSON] Bộ đếm tổng hợp cho trường "summary" trong báo cáo.
    count_with_refs = 0  # Số bài có ít nhất 1 reference SAU dedup.
    total_versions = 0  # Tổng số version đã duyệt.
    versions_from_papers = 0  # Số version lấy reference từ papers/*.bib.
    versions_with_no_refs = 0  # Số version không lấy được ref sau parse.
    report_papers: dict[str, dict] = {}  # Thống kê chi tiết theo arxiv_id.
    total_raw_references = 0  # Tổng ref trước dedup trên mọi bài/phiên bản.
    total_unique_references = 0  # Tổng ref SAU dedup của mọi bài.
    # [THÊM] Thống kê lỗi/cảnh báo dedup.
    dedup_issue_counts: Counter[str] = Counter()
    papers_with_dedup_issues = 0
    # [THÊM] Đếm các phiên bản không trích xuất được ref theo nguyên nhân.
    reference_issue_counts: Counter[str] = Counter()
    bbl_issue_counts: Counter[str] = Counter()  # [THÊM] Đếm lỗi chuyển đổi .bbl.

    for paper_dir in paper_dirs:
        paper = paper_dir.name
        paper_output = output_dir / paper
        paper_output.mkdir(parents=True, exist_ok=True)
        _remove_legacy_outputs(output_dir, paper_output)
        version_references: dict[str, list[dict]] = {}
        # [MOI - JSON] Mỗi version lưu số refs, nguồn và lỗi (nếu có).
        version_report: dict[str, dict] = {}

        for version_dir in sorted(p for p in paper_dir.iterdir() if p.is_dir()):
            version = version_dir.name
            tex_path = version_dir / "merged.tex"
            refs: list[dict] = []
            source = "none"  # Mặc định chưa tìm thấy nguồn reference.
            errors: list[str] = []  # Lưu lỗi đọc/parse thay vì dừng toàn pipeline.
            bbl_issues: list[dict[str, str]] = []  # [THÊM] Ghi chú theo file .bbl.
            total_versions += 1  # [MOI - JSON] Đếm phiên bản đang xử lý.
            # [THÊM] Phân biệt trạng thái của từng nguồn, kể cả nguồn chưa cấu hình.
            source_checks = {
                "parsed_structure": "missing_merged_tex",
                "papers": "not_configured" if papers_dir is None else "not_checked",
                "bbl": "not_configured" if bbl_dir is None else "not_checked",
            }
            has_merged_tex = tex_path.is_file()

            # [MOI] Ưu tiên extractor cũ: lấy refs từ merged.tex nếu có.
            if has_merged_tex:
                try:
                    refs = extract_bibitems(tex_path)
                    source_checks["parsed_structure"] = "references_found" if refs else "no_references"
                    if refs:
                        source = "merged.tex"
                except Exception as exc:
                    source_checks["parsed_structure"] = "read_error"
                    errors.append(f"{tex_path}: {type(exc).__name__}: {exc}")

            # [SỬA] Kiểm tra .bib theo phiên bản, ghi rõ khi thiếu file hoặc lỗi đọc.
            if not refs and papers_dir is not None:
                try:
                    bib_paths = find_papers_bib_files(papers_dir, paper, version)
                    refs, read_errors = _read_reference_files(bib_paths, parse_papers_bib_file)
                    errors.extend(read_errors)
                    if refs:
                        source_checks["papers"] = "references_found"
                        source = "papers/.bib"
                        versions_from_papers += 1
                    elif read_errors:
                        source_checks["papers"] = "read_error"
                    else:
                        source_checks["papers"] = "no_references" if bib_paths else "no_bib_files"
                except Exception as exc:
                    source_checks["papers"] = "read_error"
                    errors.append(f"{papers_dir}: {type(exc).__name__}: {exc}")

            # [SỬA] Ghi kết quả kiểm tra bbl ngay cả khi không tìm được ref.
            if not refs and bbl_dir is not None:
                try:
                    refs, source_checks["bbl"], read_errors = _load_optional_bbl(
                        bbl_dir, paper, version, bbl_issues=bbl_issues,
                    )
                    errors.extend(read_errors)
                    if refs:
                        source = "bbl_dir_fallback"
                except Exception as exc:
                    source_checks["bbl"] = "read_error"
                    errors.append(f"{bbl_dir}: {type(exc).__name__}: {exc}")

            normalized: list[dict] = []
            bbl_parse_errors: dict[str, list[str]] = {}
            for ref in refs:
                try:
                    normalized.append(normalize_reference(parse_reference(ref)))
                except Exception as exc:
                    message = f"{type(exc).__name__}: {exc}"
                    errors.append(f"parse_reference: {message}")
                    # [THÊM] Nhận diện file .bbl có entry nhưng không parse được entry nào.
                    source_file = ref.get("source_file")
                    if source == "bbl_dir_fallback" and source_file and Path(source_file).suffix.lower() == ".bbl":
                        bbl_parse_errors.setdefault(source_file, []).append(message)
            if bbl_parse_errors:
                successful_files = {ref.get("source_file") for ref in normalized}
                for filename, failures in bbl_parse_errors.items():
                    if filename not in successful_files:
                        bbl_issues.append({
                            "file": filename,
                            "code": "BBL_PARSE_FAILED",
                            "note": f"All {len(failures)} candidate entries failed to parse. "
                                    f"First error: {failures[0]}",
                        })

            version_references[version] = normalized
            if not normalized:
                versions_with_no_refs += 1
            # [MOI - JSON] Tạo báo cáo từng version từ danh sách ĐÃ parse/normalize.
            version_report[version] = {
                "reference_count": len(normalized),  # Số ref đã parse để tính raw; chưa dedup.
                "source": source,  # merged.tex / papers/.bib / bbl_dir_fallback / none.
                "has_merged_tex": has_merged_tex,
                "source_checks": source_checks,  # [THÊM] Kết quả riêng của từng nguồn.
                "errors": errors,  # Danh sách thông báo lỗi (có thể rỗng).
            }
            # [THÊM] In lỗi chuyển đổi và lưu ghi chú theo file trong báo cáo JSON.
            reported_bbl_read_errors = set()
            if bbl_issues:
                version_report[version]["bbl_conversion_issues"] = bbl_issues
                for entry in bbl_issues:
                    bbl_issue_counts[entry["code"]] += 1
                    detail = f"{entry['file']}: {entry['note']}"
                    print(f"[BBL ERROR] {publication_id(paper)}/{version} {entry['code']}: {detail}")
                    if entry["code"] == "BBL_READ_ERROR":
                        reported_bbl_read_errors.add(detail)
            # [SỬA] Thay ghi chú chung bằng mã lỗi có thể lọc trong log và JSON.
            if not normalized:
                if refs:
                    issue = "REFERENCE_PARSE_FAILED"
                elif "read_error" in source_checks.values():
                    issue = "REFERENCE_SOURCE_READ_ERROR"
                elif {"not_configured", "missing_bbl_directory"}.intersection(source_checks.values()):
                    issue = "REFERENCE_SOURCE_CHECK_INCOMPLETE"
                else:
                    issue = "NO_REFERENCES_IN_ALL_SOURCES"
                reference_issue_counts[issue] += 1
                version_report[version]["reference_issue"] = issue
                version_report[version]["note"] = "No references were extracted from the checked sources."
                details = ", ".join(f"{name}={state}" for name, state in source_checks.items())
                print(f"[REF ERROR] {publication_id(paper)}/{version} {issue}: {details}")
            print(f"{paper}/{version}: {len(normalized)} refs [{source}]")
            for error in errors:
                if error not in reported_bbl_read_errors:
                    print(f"  [WARNING] {error}")

        # [SỬA] Thay cảnh báo key cũ bằng audit theo bài, nhóm ref và phiên bản.
        # Do not pass cite_map_dir: the old helper deletes cite_map.json when empty.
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

        if dedup_issues:
            papers_with_dedup_issues += 1
        for issue in dedup_issues:
            dedup_issue_counts[issue["code"]] += 1
            details = {key: value for key, value in issue.items() if key not in {"level", "code"}}
            print(f"[DEDUP {issue['level']}] {pub_id} {issue['code']}: "
                  f"{json.dumps(details, ensure_ascii=False)}")

        for ref in unique_refs:
            ref["source_arxiv_id"] = paper

        export_bibtex(unique_refs, paper_output / "references.bib")
        # [MOI] Luôn tạo cite_map.json, kể cả khi mapping rỗng (không đổi key).
        # Preserve the legacy format: {"2511.11709": {"old": "canonical"}}.
        (paper_output / "cite_map.json").write_text(
            json.dumps({pub_id: cite_map}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        # [MOI - JSON] TRƯỚC dedup = tổng số refs của tất cả version.
        raw_count = sum(map(len, version_references.values()))
        # [MOI - JSON] SAU dedup = số ref duy nhất của bài báo.
        unique_count = len(unique_refs)
        # [THÊM] Đếm số ref được gộp và tính tỷ lệ theo số ref trước dedup.
        removed_count = raw_count - unique_count
        reduction_pct = _percentage(removed_count, raw_count)
        # [MOI - JSON] Cộng dồn lên toàn bộ corpus.
        total_raw_references += raw_count
        total_unique_references += unique_count
        if unique_refs:
            count_with_refs += 1
        # [MOI - JSON] Lưu kết quả theo arxiv_id, gồm các version và kết quả dedup.
        report_papers[paper] = {
            "status": "with_refs" if unique_refs else "no_refs",  # Có/không trích xuất được ref.
            "versions": version_report,  # Chi tiết của v1, v2, ...
            "raw_references": raw_count,  # Tổng refs trước dedup.
            "unique_references": unique_count,  # Tổng refs sau dedup.
            "deduplicated_count": removed_count,  # Số refs bị gộp do trùng.
            "dedup_reduction_pct": reduction_pct,  # [THÊM]
            "citation_key_replacements": len(cite_map),  # Số key cần đổi tên.
            "ambiguous_citation_keys": ambiguous,  # Key mapping nhập nhằng cần kiểm tra.
            "dedup_issues": dedup_issues,  # [THÊM] Bằng chứng để tra lại từng bài.
            "output_files": ["references.bib", "cite_map.json"],  # Hai file trên mỗi bài.
        }
        print(
            f"[DONE] {paper}: {raw_count} "
            f"raw -> {unique_count} unique; removed={removed_count} "
            f"({_format_percentage(reduction_pct)}); output = references.bib + cite_map.json\n"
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
        "versions_recovered_from_papers_bib": versions_from_papers,  # Lấy từ .bib gốc.
        "versions_without_refs": versions_with_no_refs,  # Không parse được ref.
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
            "reference_issue_counts": dict(sorted(reference_issue_counts.items())),  # [THÊM]
            "bbl_conversion_issue_counts": dict(sorted(bbl_issue_counts.items())),  # [THÊM]
        },
        "papers": report_papers,
    }
    # [MOI - JSON] Chỉ tạo 1 file thống kê CHUNG tại root reference_output/.
    # Trong từng thư mục bài vẫn chỉ có references.bib và cite_map.json.
    report_path = output_dir / "reference_processing_summary.json"  # Đường dẫn file báo cáo.
    # [MOI - JSON] Ghi JSON: UTF-8, giữ Unicode, thụt lề 2 spaces.
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("[REPORT]", report_path)  # In vị trí file vừa tạo.
    # [THÊM] File thống kê dùng cùng dữ liệu với báo cáo của lần chạy này.
    if statistics_path is not None:
        _write_reference_statistics(
            statistics_path, report["summary"], root_dir=root_dir,
            papers_dir=papers_dir, bbl_dir=bbl_dir, max_papers=max_papers,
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
        f"({_format_percentage(references_removed_by_dedup_pct)} of before dedup)"
    )
    print("[SUMMARY]", report["summary"])  # In thống kê tổng quan.
    return summary


if __name__ == "__main__":
    project_dir = Path(__file__).resolve().parents[1]
    default_root = project_dir / "parsed_structure" / "parsed_structure"
    default_papers = project_dir / "papers"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=default_root)
    parser.add_argument("--output", default="reference_output")
    # [SỬA] Tự dùng papers/ nếu có; vẫn cho chạy với merged.tex và bbl/ khi thư mục này vắng.
    parser.add_argument("--papers-dir", type=Path, default=default_papers if default_papers.is_dir() else None,
                        help="Folder containing original .bib files (default: Project_IntroData/papers if present)")
    # [SỬA] CLI kiểm tra bbl của dự án mặc định khi hai nguồn trước không có ref.
    parser.add_argument("--bbl-dir", default=Path(__file__).resolve().parents[1] / "bbl",
                        help="BibTeX/BBL fallback directory (default: Project_IntroData/bbl)")
    # [MOI] Giới hạn số bài để test; mặc định xử lý tất cả.
    parser.add_argument("--max-papers", type=int, default=None, help="Process N papers for testing")
    # Accept previous command-line option without copying any files.
    parser.add_argument("--no-copy-source-bibs", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    # [THÊM] Chỉ lần chạy toàn bộ corpus của dự án cập nhật JSON trong Jupyter Book.
    output_dir = Path(args.output)
    report_dir = project_dir.parent / "Report_Intro_Data"
    statistics_path = output_dir / "reference_statistics.json"
    if args.max_papers is None and args.root.resolve() == default_root.resolve() and report_dir.is_dir():
        statistics_path = report_dir / "milestone2" / "reference_statistics.json"
    process_dataset(
        root_dir=args.root,
        output_dir=output_dir,
        papers_dir=args.papers_dir,
        bbl_dir=Path(args.bbl_dir) if args.bbl_dir else None,
        max_papers=args.max_papers,
        statistics_path=statistics_path,
    )
