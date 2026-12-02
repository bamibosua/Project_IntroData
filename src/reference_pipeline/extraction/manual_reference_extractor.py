"""Extract CSL, custom bibentry commands and hand-written TeX references."""

from __future__ import annotations

import re
from hashlib import blake2b

# [SỬA] Import theo cấu trúc package mới của pipeline.
from .reference_extractor import _BIBLIOGRAPHIC_DETAIL, iter_reference_sections, read_balanced_group
from ..processing.reference_parser import parse_manual_text, parse_reference


_CSL_ENV = re.compile(
    r"\\begin\s*\{CSLReferences\}(?:\s*\{\d+\}){0,2}(.*?)\\end\s*\{CSLReferences\}",
    re.IGNORECASE | re.DOTALL,
)
_CSL_ANCHOR = re.compile(r"\\hypertarget\s*\{ref-([^{}]+)\}\s*\{\s*\}")
_CSL_INLINE = re.compile(r"\\CSLRightInline\s*\{")
_BIBENTRY = re.compile(r"\\bibentry\s*\{")
_ENTRY_ANCHOR = re.compile(r"^\s*\\hypertarget\s*\{([^{}]+)\}\s*\{\s*\}")
# Boundaries for visible labels and layout commands inside a References section.
_LABEL = re.compile(
    r"^\s*(?:\{\[\}([\w. -]+)\{\]\}|(?:\[|\\lbrack\s*)([\w. -]+)\]|"
    r"\{\s*(\d+)[.)]\s*\}|(\d+)[.)])\s*"
)
_ITEM = re.compile(r"^\\item\b(?:\s*\[((?:\{[^{}]*\}|[^\]{}])+)\]|\s*\{\s*\})?\s*")
_ITEM_START = r"\\(?:item|hypertarget|noindent|qquad|lbrack)\b|\{\s*\d+[.)]\s*\}|\{\[\}\d+\{\]\}|\[\d+\]|\d+[.)]\s"
_SEPARATORS = re.compile(
    r"\\newline\b\s*\\newline\b|\\par\b\s*\\(?:smallskip|medskip|bigskip)\b"
    r"|\\par\b\s*\\vspace\*?\s*\{[^{}]*\}|\n[ \t]*\n"
    r"|\\\\[ \t]*\n(?=[ \t]*[^\n,\\]+,\s*(?:[A-Z]\.|[A-Z][a-z]+\b))"
    rf"|\n(?=[ \t]*(?:{_ITEM_START}))"
)
_ENTRY_LAYOUT = re.compile(
    r"^(?:\s*\\(?:noindent|qquad|quad|small|medskip|bigskip|raggedright)\b|"
    r"\s*\\hang(?:indent|after)\s*=\s*[+-]?\d+(?:\.\d+)?(?:em|ex|pt|cm|mm|in)?(?=\s|\\))*\s*",
)
_LAYOUT_ENV = re.compile(
    r"(?m)^[ \t]*\\(?:begin|end)\{(?:hangparas|hangref|sloppypar)\}"
    r"(?:[ \t]*\{[^{}]*\}){0,2}[ \t]*$"
)
_VANCOUVER = re.compile(
    r"^(?P<authors>[^.]+?\b[A-Z]{1,5}(?:,\s*et al)?)\.\s+"
    r"(?P<title>.+?)\.\s+(?P<journal>.+?)\.\s+(?P<year>(?:18|19|20)\d{2})\b"
)
def build_manual_reference(raw: str, key: str | None, source_file: str, *, csl: bool = False) -> dict:
    # A CSL Vancouver entry has explicit sentence boundaries. For other manual
    # formats the shared parser reads the original TeX before choosing any fields.
    fields = {}
    if csl and (vancouver := _VANCOUVER.match(" ".join(raw.split()))):
        authors = vancouver["authors"].split(", ")
        fields = {
            "authors": authors, "author_text": " and ".join(authors),
            "title": vancouver["title"], "journal": vancouver["journal"],
            "year": int(vancouver["year"]),
        }
    if not key:
        digest = blake2b(" ".join(raw.split()).encode("utf-8"), digest_size=6).hexdigest()
        key = f"manual_{digest}"
    return {
        **fields,
        "citation_key": key.strip(),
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
                entries.append(build_manual_reference(raw.strip(), anchor[1], source_file, csl=True))
    return entries


def _bibentry_references(text: str, source_file: str) -> list[dict]:
    entries = []
    for command in _BIBENTRY.finditer(text):
        body, _ = read_balanced_group(text, command.end() - 1)
        if body and (anchor := _ENTRY_ANCHOR.match(body)):
            raw = body[anchor.end():].strip()
            if raw:
                entries.append(build_manual_reference(raw, anchor[1], source_file))
    return entries


def _plain_references(text: str, source_file: str) -> list[dict]:
    entries = []
    for _, block in iter_reference_sections(text):
        block = re.sub(r"^\s*(?:\\label\{[^{}]*\})?\}?\s*", "", block)
        block = re.sub(r"(?m)^[ \t]*\\addcontentsline\{[^{}]*\}\{[^{}]*\}\{[^{}]*\}[ \t]*$", "", block)
        block = _LAYOUT_ENV.sub("", block)
        for part in _SEPARATORS.split(block):
            raw = _ENTRY_LAYOUT.sub("", part.strip(), count=1)
            key = None
            item = _ITEM.match(raw)
            if item:
                label = item[1] or ""
                label = re.sub(r"\\[A-Za-z]+|[{}\[\]]", "", label).strip()
                key = "_".join(label.split()) or None
                raw = raw[item.end():]
            if marker := _ENTRY_ANCHOR.match(raw) or _LABEL.match(raw):
                key = "_".join(next(group for group in marker.groups() if group).split())
                raw = raw[marker.end():]
            raw = re.sub(r"\\{2}(?:\[[^\]]+\])?\s*$", "", raw).strip()
            if not raw:
                continue
            fields = parse_manual_text(raw)
            entry = build_manual_reference(raw, key, source_file)
            if fields:
                entry["manual_fields"] = fields
                entries.append(entry)
            elif (key and key.isdecimal() and any(char.isalpha() for char in raw)) or (
                (key or item) and (_BIBLIOGRAPHIC_DETAIL.search(raw) or re.search(r"\b(?:18|19|20)\d{2}\b", raw))
            ):
                entries.append(entry)
            elif not (key or item):
                # For an unlabelled paragraph, require names plus a second
                # bibliographic field before promoting it to a reference.
                parsed = parse_reference({**entry, "aas_bibliography": True})
                if parsed["authors"] and (parsed["title"] or parsed["year"] and (
                    parsed["venue"] or parsed["entry_type"] == "techreport" and parsed.get("number")
                )):
                    if "parsed_as_aas_journal" in parsed["parse_notes"]:
                        entry["aas_bibliography"] = True
                    entries.append(entry)
    return entries


def extract_manual_references(text: str, source_file: str) -> list[dict]:
    # [THÊM] Đọc dạng có anchor trước để giữ citation key của tài liệu.
    return (
        _csl_references(text, source_file)
        or _bibentry_references(text, source_file)
        or _plain_references(text, source_file)
    )
