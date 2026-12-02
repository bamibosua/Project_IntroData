"""Export parsed references to BibTeX and optionally JSONL."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TextIO

# [SỬA] Import theo cấu trúc package mới của pipeline.
from ..extraction.reference_extractor import read_balanced_group

VALID_TYPES = {
    "article", "book", "inproceedings", "incollection", "phdthesis",
    "mastersthesis", "techreport", "manual", "misc",
}

# Thứ tự xuất field theo từng entry_type (khớp cấu trúc BIB mẫu)
FIELD_ORDER_BY_TYPE: dict[str, list[str]] = {
    "article": [
        "title", "author", "journal", "volume", "number",
        "pages", "year", "doi", "eprint", "archiveprefix", "primaryclass",
        "url", "note", "publisher",
    ],
    "book": [
        "title", "author", "edition", "series", "volume",
        "publisher", "address", "year", "isbn", "doi", "url", "note",
    ],
    "inproceedings": [
        "title", "author", "editor", "booktitle", "series", "volume",
        "pages", "publisher", "year", "month", "doi", "organization", "note",
    ],
    "incollection": [
        "title", "author", "editor", "booktitle", "series", "volume",
        "pages", "publisher", "address", "year", "doi", "url", "note",
    ],
    "phdthesis": [
        "title", "author", "year", "school", "doi", "url", "note",
    ],
    "mastersthesis": [
        "title", "author", "year", "school", "doi", "url", "note",
    ],
    "techreport": [
        "title", "author", "institution", "number", "year", "doi", "url", "note",
    ],
    "manual": [
        "title", "author", "organization", "year", "url", "doi", "note",
    ],
    "misc": [
        "title", "author", "journal", "volume", "number",
        "pages", "year", "doi", "eprint", "archiveprefix", "primaryclass", "url", "note",
    ],
}

# Các trường không escape ký tự đặc biệt (URL/DOI có thể chứa & % _)
NO_ESCAPE_FIELDS = {"doi", "url", "eprint", "archiveprefix", "isbn"}


def _escape_special(text: str) -> str:
    """Escape & % # chưa được escape (tránh lỗi khi biên dịch LaTeX)."""
    return re.sub(r"(?<!\\)([&%#])", r"\\\1", text)


def _clean_value(value, escape: bool = True) -> str:
    """Bỏ khoảng trắng thừa, cân bằng ngoặc, escape ký tự đặc biệt.
    Không escape {} vì có thể dùng để bảo vệ chữ hoa (vd {NASA})."""
    text = re.sub(r"\s+", " ", str(value)).strip()
    # An unmatched final backslash would escape the field's closing brace.
    trailing_slashes = len(text) - len(text.rstrip("\\"))
    if trailing_slashes % 2:
        text = text[:-1].rstrip()
    depth = 0
    for token in re.finditer(r"\\.|[{}]", text):
        ch = token[0]
        depth += 1 if ch == "{" else -1 if ch == "}" else 0
        if depth < 0:
            break
    if depth != 0:
        # Drop unmatched grouping braces but preserve escaped literal braces.
        text = re.sub(r"(\\.)|[{}]", lambda m: m[1] or "", text)
    if escape:
        text = _escape_special(text)
    return text


def _format_pages(pages) -> str:
    """682 -> 682 ; 1801-1803 / 1801–1803 -> 1801--1803"""
    text = str(pages).strip()
    return re.sub(r"\s*[-–—]+\s*", "--", text)


def _make_key(ref: dict, index: int, seen: set) -> str:
    key = ref.get("citation_key") or f"ref{index}"
    key = re.sub(r"[\s,{}]", "", key)
    base, n = key, 1
    while key in seen:
        n += 1
        key = f"{base}_{n}"
    seen.add(key)
    return key


def _raw_to_note(raw: str, limit: int = 300) -> str:
    """Chuyển raw LaTeX thành văn bản thường để làm note."""
    text = re.sub(r"\\[a-zA-Z@]+\*?", " ", raw)
    text = text.replace("{", " ").replace("}", " ").replace("~", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _build_fields(ref: dict, entry_type: str) -> dict:
    fields: dict[str, str] = {}

    if ref.get("title"):
        fields["title"] = ref["title"]

    author = ref.get("author_text") or " and ".join(ref.get("authors") or [])
    if author:
        fields["author"] = author

    # journal / booktitle: ưu tiên trường riêng, sau đó mới dùng venue
    journal   = ref.get("journal")
    booktitle = ref.get("booktitle")
    venue     = ref.get("venue")

    if entry_type == "article":
        journal = journal or venue
    elif entry_type in {"inproceedings", "incollection"}:
        booktitle = booktitle or venue

    if journal and entry_type in {"article", "misc"}:
        fields["journal"] = journal
    if booktitle and entry_type in {"inproceedings", "incollection"}:
        fields["booktitle"] = booktitle

    # Số học chung
    for key in ("volume", "number"):
        if ref.get(key):
            fields[key] = str(ref[key])
    if ref.get("pages"):
        fields["pages"] = _format_pages(ref["pages"])

    if ref.get("year"):
        fields["year"] = str(ref["year"])
    if ref.get("doi"):
        fields["doi"] = ref["doi"]

    # --- @book: edition, publisher, address, isbn, series ---
    if entry_type == "book":
        for key in ("edition", "series"):
            if ref.get(key):
                fields[key] = str(ref[key])
        if ref.get("publisher"):
            fields["publisher"] = ref["publisher"]
        if ref.get("address"):
            fields["address"] = ref["address"]
        if ref.get("isbn"):
            fields["isbn"] = ref["isbn"]
    else:
        if ref.get("publisher"):
            fields["publisher"] = ref["publisher"]

    # Container metadata for conference papers and chapters.
    if entry_type in {"inproceedings", "incollection"}:
        for key in ("series", "organization", "month", "address", "editor"):
            if ref.get(key):
                fields[key] = str(ref[key])

    # Preserve an explicitly stated report institution or citation credit.
    if entry_type == "techreport" and ref.get("institution"):
        fields["institution"] = ref["institution"]
    if ref.get("note"):
        fields["note"] = ref["note"]

    # --- @manual: organization ---
    if entry_type == "manual":
        if ref.get("organization"):
            fields["organization"] = ref["organization"]

    # [SỬA] Bỏ điều kiện phải có arxiv_id mới xuất eprint hoặc primaryClass.
    for key in ("eprint", "archiveprefix", "primaryclass"):
        if ref.get(key):
            fields[key] = ref[key]

    # [THÊM] Bổ sung metadata arXiv còn thiếu và ưu tiên giá trị gốc.
    arxiv_id = ref.get("arxiv_id")
    archive_prefix = fields.get("archiveprefix", "").strip().casefold()
    if arxiv_id and archive_prefix in ("", "arxiv"):
        fields.setdefault("eprint", arxiv_id)
        if fields["eprint"].strip() == arxiv_id:
            fields.setdefault("archiveprefix", "arXiv")
    if ref.get("url"):
        fields["url"] = ref["url"]

    # misc không có title: giữ lại nội dung gốc (đã bỏ lệnh LaTeX)
    if entry_type == "misc" and not (fields.get("title") or fields.get("note")):
        raw = ref.get("raw_content", "")
        if raw:
            fields["note"] = _raw_to_note(raw)

    return fields


# [THÊM] Chỉ tách "and" ở ngoài ngoặc để giữ nguyên tên tác giả tập thể.
_AUTHOR_TOKENS = re.compile(r"\\.|[{}]|(?<!\S)and(?!\S)", re.IGNORECASE)


def _split_bibtex_authors(value: str) -> list[str]:
    pieces = []
    start = depth = 0
    for match in _AUTHOR_TOKENS.finditer(value):
        token = match.group()
        if token == "{":
            depth += 1
        elif token == "}":
            depth = max(0, depth - 1)
        elif depth == 0 and token.lower() == "and":
            pieces.append(value[start:match.start()])
            start = match.end()
    pieces.append(value[start:])

    authors = []
    for piece in pieces:
        author = piece.strip()
        if author.startswith("{"):
            inner, end = read_balanced_group(author, 0)
            if inner is not None and end == len(author):
                author = inner.strip()
        if author:
            authors.append(author)
    return authors


def _jsonl_record(paper_id: str, entry_type: str, key: str, fields: dict[str, str]) -> dict:
    year = fields.get("year", "")
    return {
        "arxiv_id": paper_id,
        "citation_key": key,
        "entry_type": entry_type,
        "title": fields.get("title", ""),
        "authors": _split_bibtex_authors(fields.get("author", "")),
        "year": int(year) if re.fullmatch(r"\d{4}", year) else None,
        "doi": fields.get("doi", ""),
        "journal": fields.get("journal", ""),
        "url": fields.get("url", ""),
    }


def export_bibtex(
    refs: list[dict], output_path, *, jsonl: TextIO | None = None, paper_id: str = "",
) -> None:
    if jsonl is not None and not paper_id:
        raise ValueError("paper_id is required for JSONL export")

    lines = []
    jsonl_lines = []
    seen_keys: set[str] = set()

    for i, ref in enumerate(refs):
        entry_type = ref.get("entry_type") or "misc"
        if entry_type not in VALID_TYPES:
            entry_type = "misc"

        key = _make_key(ref, i, seen_keys)
        fields = _build_fields(ref, entry_type)

        order = FIELD_ORDER_BY_TYPE.get(entry_type, FIELD_ORDER_BY_TYPE["misc"])
        ordered = [k for k in order if k in fields]
        ordered += [k for k in fields if k not in order]   # trường dư xuất cuối

        width = max((len(k) for k in ordered), default=0)
        # [THÊM] BibTeX và JSONL dùng chung citation key và các trường đã chuẩn hóa.
        clean_fields = {
            k: _clean_value(fields[k], escape=k not in NO_ESCAPE_FIELDS)
            for k in ordered
        }
        body = ",\n".join(f"  {k.ljust(width)} = {{{value}}}" for k, value in clean_fields.items())
        lines.append(f"@{entry_type}{{{key},\n{body}\n}}\n")
        if jsonl is not None:
            record = _jsonl_record(paper_id, entry_type, key, clean_fields)
            jsonl_lines.append(json.dumps(record, ensure_ascii=False) + "\n")

    Path(output_path).write_text("\n".join(lines), encoding="utf-8")
    if jsonl is not None:
        jsonl.writelines(jsonl_lines)
