"""Extract CSL, custom bibentry commands and hand-written TeX references."""

from __future__ import annotations

import re
from hashlib import blake2b

# [SỬA] Import theo cấu trúc package mới của pipeline.
from .reference_diagnostics import iter_reference_sections
from .reference_extractor import read_balanced_group


_CSL_ENV = re.compile(
    r"\\begin\s*\{CSLReferences\}(?:\s*\{\d+\}){0,2}(.*?)\\end\s*\{CSLReferences\}",
    re.IGNORECASE | re.DOTALL,
)
_CSL_ANCHOR = re.compile(r"\\hypertarget\s*\{ref-([^{}]+)\}\s*\{\s*\}")
_CSL_INLINE = re.compile(r"\\CSLRightInline\s*\{")
_BIBENTRY = re.compile(r"\\bibentry\s*\{")
_ENTRY_ANCHOR = re.compile(r"^\s*\\hypertarget\s*\{([^{}]+)\}\s*\{\s*\}")
_LABEL = re.compile(
    r"^\s*(?:\\noindent\s*)?(?:\{\[\}([\w.-]+)\{\]\}|\[([\w.-]+)\]|(\d+)[.)])\s*"
)
_SEPARATORS = re.compile(
    r"\\newline\b\s*\\newline\b|\\par\b\s*\\(?:smallskip|medskip|bigskip)\b"
    r"|\n[ \t]*\n|\n(?=[ \t]*\\noindent\s*\[)"
)
_AUTHOR_YEAR = re.compile(
    r"^(?P<author>[A-ZÀ-ÖØ-Þ][^()]{2,300}?)"
    r"(?:\s*\((?P<parenthesized>(?:18|19|20)\d{2})[a-z]?\)\s*[.,]?"
    r"|,\s*(?P<comma_year>(?:18|19|20)\d{2})[a-z]?\.)\s*(?P<body>.+)$"
)
_YEAR = re.compile(r"\b(?:18|19|20)\d{2}\b")
_SENTENCE_BREAK = re.compile(r"(?<!\b[A-Z])\.\s+")
_VANCOUVER = re.compile(
    r"^(?P<authors>[^.]+?\b[A-Z]{1,5}(?:,\s*et al)?)\.\s+"
    r"(?P<title>.+?)\.\s+(?P<journal>.+?)\.\s+(?P<year>(?:18|19|20)\d{2})\b"
)
_TITLE_QUOTED = re.compile(r"\x60\x60(.+?)''|“(.+?)”|(?<!\\)\"(.+?)(?<!\\)\"")
_EMPH = re.compile(r"\\(?:emph|textit)\s*\{")


def _metadata(raw: str, *, csl: bool) -> dict:
    # [THÊM] Ưu tiên tiêu đề có định dạng rõ ràng và năm đi kèm nhóm tác giả.
    flat = " ".join(raw.split())
    author_year = _AUTHOR_YEAR.match(flat)
    fields = {}
    body = flat
    if csl and (vancouver := _VANCOUVER.match(flat)):
        authors = vancouver["authors"].split(", ")
        return {
            "authors": authors, "author_text": " and ".join(authors),
            "title": vancouver["title"], "journal": vancouver["journal"],
            "year": int(vancouver["year"]),
        }
    if author_year and _SENTENCE_BREAK.search(author_year["author"]):
        author_year = None
    if author_year:
        fields["author_text"] = author_year["author"].strip(" ,.")
        fields["year"] = int(author_year["parenthesized"] or author_year["comma_year"])
        body = author_year["body"]

    quoted = _TITLE_QUOTED.search(body)
    emphasis = _EMPH.match(body)
    if quoted:
        fields["title"] = next(group for group in quoted.groups() if group).strip(" .,:")
        if csl and not author_year:
            fields["author_text"] = body[:quoted.start()].strip(" ,.")
    elif emphasis:
        title, _ = read_balanced_group(body, emphasis.end() - 1)
        if title:
            fields["title"] = title.strip(" .,:")
    else:
        parts = _SENTENCE_BREAK.split(body)
        if author_year:
            fields["title"] = parts[0].strip(" .,:")
        elif len(parts) >= 3 and _YEAR.search(body):
            fields["author_text"], fields["title"] = parts[:2]
            # CSL dạng Vancouver thường đặt năm sau tên tạp chí.
            if csl and (year := _YEAR.search(" ".join(parts[2:]))):
                fields["year"] = int(year.group())
                if not _YEAR.search(parts[2]):
                    fields["journal"] = parts[2].strip(" .,:")

    if author_text := fields.get("author_text"):
        authors = [
            part.strip(" ,") for part in re.split(r"\s+(?:and|\\&)\s+", author_text)
            if part.strip(" ,")
        ]
        fields.update(authors=authors, author_text=" and ".join(authors))
    return fields


def _record(raw: str, key: str | None, source_file: str, *, csl: bool = False) -> dict:
    # [THÊM] Key tự sinh dựa trên nội dung để giữ ổn định giữa các phiên bản.
    if not key:
        digest = blake2b(" ".join(raw.split()).encode("utf-8"), digest_size=6).hexdigest()
        key = f"manual_{digest}"
    return {
        **_metadata(raw, csl=csl),
        "citation_key": key.strip(),
        "entry_type": "misc",
        "raw_content": raw,
        "source_file": source_file,
    }


def _csl_references(text: str, source_file: str) -> list[dict]:
    entries = []
    for env in _CSL_ENV.finditer(text):
        block = env[1]
        anchors = list(_CSL_ANCHOR.finditer(block))
        for index, anchor in enumerate(anchors):
            end = anchors[index + 1].start() if index + 1 < len(anchors) else len(block)
            body = block[anchor.end():end]
            if inline := _CSL_INLINE.search(body):
                raw, _ = read_balanced_group(body, inline.end() - 1)
            else:
                raw = re.sub(r"\\leavevmode(?:\\vadjust\s+pre\s*\{)?\s*$", "", body)
                raw = _LABEL.sub("", raw.strip())
            if raw and raw.strip():
                entries.append(_record(raw.strip(), anchor[1], source_file, csl=True))
    return entries


def _bibentry_references(text: str, source_file: str) -> list[dict]:
    entries = []
    for command in _BIBENTRY.finditer(text):
        body, _ = read_balanced_group(text, command.end() - 1)
        if body and (anchor := _ENTRY_ANCHOR.match(body)):
            raw = body[anchor.end():].strip()
            if raw:
                entries.append(_record(raw, anchor[1], source_file))
    return entries


def _plain_references(text: str, source_file: str) -> list[dict]:
    entries = []
    for _, block in iter_reference_sections(text):
        block = re.sub(r"^\s*(?:\\label\{[^{}]*\})?\}?\s*", "", block)
        block = re.sub(r"(?m)^[ \t]*\\addcontentsline\{[^{}]*\}\{[^{}]*\}\{[^{}]*\}[ \t]*$", "", block)
        for part in _SEPARATORS.split(block):
            raw = part.strip()
            label = _LABEL.match(raw)
            if label:
                raw = raw[label.end():].strip()
            if len(raw) < 20:
                continue
            if label and _YEAR.search(raw):
                entries.append(_record(raw, next(group for group in label.groups() if group), source_file))
            elif _AUTHOR_YEAR.match(" ".join(raw.split())):
                entries.append(_record(raw, None, source_file))
    return entries


def extract_manual_references(text: str, source_file: str) -> list[dict]:
    # [THÊM] Đọc dạng có anchor trước để giữ citation key của tài liệu.
    return (
        _csl_references(text, source_file)
        or _bibentry_references(text, source_file)
        or _plain_references(text, source_file)
    )
