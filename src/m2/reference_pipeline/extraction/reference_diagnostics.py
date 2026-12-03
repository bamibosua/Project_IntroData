"""Inspect the TeX of papers without extracted references."""

from __future__ import annotations

import re
from pathlib import Path

# [SỬA] Import theo cấu trúc package mới của pipeline.
from .reference_extractor import find_unkeyed_bibitems, iter_reference_sections, remove_latex_comments
from ..exporting.reference_output_layout import EMPTY_MERGED_TEX, MANUAL_REFERENCES


# [THÊM] Dùng heading nguyên cụm và dấu hiệu trong nội dung để tìm reference viết tay.
_STRUCTURED_REF_RE = re.compile(
    r'\\(?:bibitem|harvarditem|reference|refitem|bib|bibliography|addbibresource|printbibliography)\b'
    r'|^[ \t]*@[a-z][\w-]*[ \t]*[{(]',
    re.IGNORECASE | re.MULTILINE,
)
_MANUAL_LABEL_RE = re.compile(
    r'^[ \t]*(?:\\item\b|(?:\[\s*\d+\s*\]|\(\s*\d+\s*\)|\d+[.)])(?=[ \t]+))',
    re.MULTILINE,
)
_REF_IDENTIFIER_RE = re.compile(
    r'\b10\.\d{4,9}/[^\s{}]+|\barxiv(?:\s*:[ \t]*|\.org/(?:abs|pdf)/)\d{4}\.\d{4,5}\b',
    re.IGNORECASE,
)
_AUTHOR_START_RE = re.compile(
    r'^[ \t]*(?:(?:[A-Z]\.[ \t]*)+[^\W\d_][\w’\x27.-]+'
    r'|[A-Z][\w’\x27.-]+(?:[ \t]+[A-Z][\w’\x27.-]+){0,2}'
    r'(?:[ \t]*,[ \t]*[A-Z]|[ \t]+(?:et al\.[ \t]*)?\((?:19|20)\d{2}))',
)
_REF_YEAR_RE = re.compile(r'\b(?:19|20)\d{2}[a-z]?\b')


def manual_reference_evidence(text: str) -> dict:
    """Return review evidence for a likely hand-written bibliography block."""
    # [THÊM] Nhận danh mục viết tay có bibitem rỗng ngay cả khi thiếu heading.
    if unkeyed := find_unkeyed_bibitems(text):
        first, end = unkeyed[0]
        if len(unkeyed) > 1:
            end = min(end, unkeyed[1][0].start())
        return {
            "format": "unkeyed_bibitem",
            "heading": "thebibliography",
            "heading_line": text.count("\n", 0, first.start()) + 1,
            "label_count": len(unkeyed),
            "preview": " ".join(text[first.end():end].lstrip()[:330].split()),
        }
    for heading, block in iter_reference_sections(text):
        if _STRUCTURED_REF_RE.search(block):
            continue
        label_count = sum(1 for _ in _MANUAL_LABEL_RE.finditer(block))
        identifier_count = sum(1 for _ in _REF_IDENTIFIER_RE.finditer(block))
        # [THÊM] Nhận cả mục xuống dòng giữa tên tác giả và năm.
        lines = block.splitlines()
        author_year_lines = sum(
            bool(_AUTHOR_START_RE.match(line) and any(
                _REF_YEAR_RE.search(part) for part in lines[index:index + 2]
            ))
            for index, line in enumerate(lines)
        )
        if label_count or identifier_count or author_year_lines:
            return {
                'heading': heading.group('wrapped') or heading.group('plain') or heading[0].strip(),
                'heading_line': text.count('\n', 0, heading.start()) + 1,
                'label_count': label_count,
                'identifier_count': identifier_count,
                'author_year_lines': author_year_lines,
                'preview': ' '.join(block.lstrip()[:330].split()),
            }
    return {}


def merged_tex_path(version_dir: Path) -> Path:
    # [THÊM] Ưu tiên merged.tex và chấp nhận tên merge.tex của dữ liệu cũ.
    standard = version_dir / "merged.tex"
    if standard.is_file():
        return standard
    legacy = version_dir / "merge.tex"
    return legacy if legacy.is_file() else standard


def diagnose_no_references(paper_dir: Path) -> dict:
    """Identify a no-reference subgroup and record the supporting TeX evidence."""
    versions = {}
    for version_dir in sorted(path for path in paper_dir.iterdir() if path.is_dir()):
        tex = merged_tex_path(version_dir)
        details = {"file": tex.name}
        try:
            text = tex.read_text(encoding="utf-8-sig", errors="replace")
        except FileNotFoundError:
            details["status"] = "missing"
        except OSError as exc:
            details.update(status="read_error", error=f"{type(exc).__name__}: {exc}")
        else:
            content = remove_latex_comments(text)
            if not content.strip():
                details["status"] = "empty"
            elif evidence := manual_reference_evidence(content):
                details.update(status="manual", manual_reference_evidence=evidence)
            else:
                details["status"] = "no_manual_evidence"
        versions[version_dir.name] = details

    # [THÊM] Cần bằng chứng viết tay hoặc tất cả phiên bản có TeX rỗng để xếp nhóm.
    statuses = {details["status"] for details in versions.values()}
    if "manual" in statuses:
        group = MANUAL_REFERENCES
    elif statuses == {"empty"}:
        group = EMPTY_MERGED_TEX
    else:
        group = None
    return {"group": group, "versions": versions}
