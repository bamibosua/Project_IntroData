"""Heuristic parser for free-form LaTeX \\bibitem contents.

There is no universal grammar for the text inside \\bibitem. This module
extracts high-confidence fields when possible and always preserves raw_content.
Uncertain fields are left as None rather than fabricated.
"""
from __future__ import annotations

import re
from typing import Any

from .reference_classify import classify_reference
from .reference_parser_helpers import (
    ARXIV_ID_PATTERN,
    ARXIV_ID_RE,
    ARXIV_RE,
    ARXIV_URL_RE,
    DOI_RE,
    EXPLICIT_ARXIV_RE,
    QUOTED_TITLE_RE,
    URL_RE,
    _clean_doi,
    _extract_address,
    _extract_edition,
    _extract_publisher,
    _extract_title,
    _parse_bibinfo,
    _read_group,
    _split_author_names,
    _strip_latex_markup,
    looks_like_author_list,
)
from .reference_parser_structured import (
    _AAS_AUTHOR_LIST_RE,
    _CONTAINER_ADDRESS,
    _bibliography_macro_calls,
    _parse_aas_journal_reference,
    _parse_bibliography_blocks,
    _parse_declared_citation,
    _parse_marked_reference,
    _parse_marked_year_locator,
    _parse_physics_astronomy_ref,
    _parse_revtex,
    _parse_title_first_list_reference,
)
from .reference_parser_manual import (
    _parse_author_year_reference,
    _parse_manual_author_title_reference,
    _parse_quoted_reference,
    _parse_year_first_reference,
    parse_manual_text,
)

__all__ = [
    "QUOTED_TITLE_RE",
    "looks_like_author_list",
    "parse_manual_text",
    "parse_reference",
]


def parse_reference(
    raw_reference: dict[str, Any], *, previous_reference: dict[str, Any] | None = None,
) -> dict[str, Any]:
    original_raw = raw_reference.get("raw_content", "")
    raw = original_raw
    if aliases := raw_reference.get("accent_aliases"):
        # Substitute only aliases whose definitions were checked by the extractor.
        raw = re.sub(r"\\([A-Za-z]+)[ \t]*", lambda m: aliases.get(m[1], m[0]), raw)
    erratum = None
    if not raw_reference.get("entry_type"):
        raw, *remainder = re.split(r";\s*(?=(?:erratum|corrigendum)\b)", raw, maxsplit=1, flags=re.I)
        if remainder:
            erratum = _strip_latex_markup(remainder[0])
    definitions = raw_reference.get("bibliography_macros") or {}
    if definitions and (lead := re.match(r"\s*see,?\s+for example,?\s*", raw, re.I)):
        raw = raw[lead.end():]
        if ";" in raw:
            first, rest = raw.split(";", 1)
            # Keep a separately authored companion citation under the original key in note.
            mentions = list(_bibliography_macro_calls(rest, definitions))
            if mentions:
                for start, finish, metadata in reversed(mentions):
                    if "journal" in metadata:
                        rest = rest[:start] + f"{metadata['journal']} {metadata['volume']}, {metadata['pages']} ({metadata['year']})" + rest[finish:]
                erratum = _strip_latex_markup(rest).strip()
                raw = first
    text = _strip_latex_markup(raw)
    # [THÊM] Đọc bibinfo một lần để giữ các trường điện tử ở mọi nhánh parse.
    bibinfo = _parse_bibinfo(raw)

    doi_match = DOI_RE.search(raw) or DOI_RE.search(text)   # DOI nằm trong \href{...}
    # Read URL arguments before collapsing TeX spaces and tildes.
    url_match = URL_RE.search(text)
    for marker in re.finditer(r"\\(?:url|nolinkurl|href|path)\s*(?=\{)", raw):
        group = _read_group(raw, marker.end())
        if group and (literal := URL_RE.fullmatch(group[0].strip())):
            url_match = literal
            break
    # [SỬA] Một đoạn số trong DOI có thể trông giống arXiv ID, ví dụ 8711.2003.
    id_text = DOI_RE.sub(" ", text)
    arxiv_match = EXPLICIT_ARXIV_RE.search(id_text) or ARXIV_RE.search(id_text)

    # Nếu raw_reference đã có sẵn metadata từ amsrefs hoặc embedded BibTeX
    pre_authors = raw_reference.get("authors")
    pre_author_text = raw_reference.get("author_text")
    pre_title = raw_reference.get("title")
    pre_year = raw_reference.get("year")
    pre_entry_type = raw_reference.get("entry_type")
    author_hint = raw_reference.get("author_hint")

    notes: list[str] = []

    # The manual extractor has already checked the entry boundaries.
    parsed = raw_reference.get("manual_fields")
    parsed_format = "manual_text" if parsed else ""
    if not (pre_title or pre_authors or pre_entry_type or parsed):
        # Explicit metadata and quote boundaries take priority over typography.
        for parsed_format, reader, data in (
            ("revtex_bibinfo", _parse_revtex, bibinfo),
            ("bibliography_blocks", _parse_bibliography_blocks, (raw, raw_reference.get("citation_label", ""))),
            ("quoted_reference", _parse_quoted_reference, raw),
            ("year_first_reference", _parse_year_first_reference, raw),
            ("title_first_list", _parse_title_first_list_reference, raw),
            ("aas_journal", lambda value: _parse_aas_journal_reference(
                value, aas_bibliography=bool(raw_reference.get("aas_bibliography")),
            ), raw),
            ("marked_year_locator", _parse_marked_year_locator, raw),
            ("marked_reference", _parse_marked_reference, raw),
            ("author_year", _parse_author_year_reference, raw),
            ("declared_citation", lambda value: _parse_declared_citation(value, definitions), raw),
            ("manual_author_title", _parse_manual_author_title_reference, raw),
            ("physics_astronomy", _parse_physics_astronomy_ref, raw),
        ):
            parsed = reader(data)
            if parsed:
                break


    # AAS uses a three-dash byline for the immediately preceding authors.
    if parsed and parsed.get("repeated_authors") and previous_reference:
        preceding_file = previous_reference.get("source_file")
        if (preceding_file and preceding_file == raw_reference.get("source_file")
                and "parsed_as_aas_journal" in previous_reference.get("parse_notes", [])):
            parsed["authors"] = previous_reference["authors"]

    if pre_title or pre_authors or pre_entry_type:
        # [SỬA] Entry có cấu trúc dùng title gốc. Chỉ đoán title cho trích dẫn dạng văn bản.
        title = pre_title
        if not title and not pre_entry_type:
            title = _extract_title(raw)
        authors = pre_authors or []
        author_text = pre_author_text or (" and ".join(authors) if authors else None)
        # BibTeX, Biber and other field-based formats provide their own metadata.
        # A year in the title or a URL is not evidence for a missing year field.
        year = pre_year
        venue = raw_reference.get("journal") or raw_reference.get("booktitle")
        extra = {k: raw_reference[k] for k in (
            "journal", "booktitle", "publisher", "volume", "number", "pages", "address", "edition", "series", "editor"
        ) if raw_reference.get(k)}
        meta = {"title": title, "authors": authors, "year": year, "venue": venue}
        notes.append("parsed_from_structured_source")
    elif parsed:
        title = parsed.get("title")
        authors = parsed.get("authors") or []
        author_text = parsed.get("author_text") or (" and ".join(authors) if authors else None)
        if not authors and author_hint and looks_like_author_list(author_hint):
            authors = _split_author_names(author_hint)
            author_text = " and ".join(authors)
        year = parsed.get("year")
        venue = parsed.get("journal") or parsed.get("booktitle")
        pre_entry_type = parsed.get("entry_type")
        extra = {k: parsed[k] for k in (
            "journal", "booktitle", "publisher", "series", "volume", "number", "pages",
            "institution", "address", "edition", "note", "editor",
        ) if parsed.get(k)}
        meta = {"title": title, "authors": authors, "year": year, "venue": venue, **extra}
        notes.append(f"parsed_as_{parsed_format}")
    else:
        # Keep fields empty when no supported layout establishes their boundaries.
        # In particular, the entire citation before a year cannot be an author list.
        author_year = re.match(r"^(.*?)(?:[ ,]*\(((?:19|20)\d{2})\)|,\s*((?:19|20)\d{2})\.)", text)
        candidate = author_hint or (author_year[1] if author_year else text)
        authors = _split_author_names(candidate) if looks_like_author_list(candidate) else []
        author_text = " and ".join(authors) if authors else None
        year = int(author_year[2] or author_year[3]) if author_year and authors else None
        title = venue = None
        meta = {"title": title, "authors": authors, "year": year, "venue": venue}
        extra = {}
        notes.append("unresolved_text_layout")

    doi = raw_reference.get("doi") or (_clean_doi(doi_match.group(0)) if doi_match else None)
    url = raw_reference.get("url") or (url_match.group(0).rstrip(".,;") if url_match else None)
    # [SỬA] Lưu eprint và primaryClass gốc độc lập với ID dùng để matching.
    eprint_fields = {
        field: raw_reference.get(field) or next(iter(bibinfo.get(field, [])), None)
        for field in ("eprint", "archiveprefix", "primaryclass")
    }
    eprint = (eprint_fields["eprint"] or "").strip()
    archive_prefix = (eprint_fields["archiveprefix"] or "").strip().casefold()
    arxiv_id = raw_reference.get("arxiv_id") or (parsed or {}).get("arxiv_id")
    if not arxiv_id and eprint and archive_prefix == "arxiv":
        arxiv_id = eprint
    if url:
        normalized_url = url.replace(r"\:", ":")
        arxiv_url_match = ARXIV_URL_RE.fullmatch(normalized_url)
        if arxiv_url_match:
            url = normalized_url
            arxiv_id = arxiv_id or arxiv_url_match.group(1)
    # [SỬA] Chỉ suy ra arXiv ID từ giá trị chưa gắn kho hoặc đã gắn arXiv.
    if not arxiv_id and archive_prefix in ("", "arxiv"):
        if eprint and ARXIV_ID_RE.fullmatch(eprint):
            arxiv_id = eprint
        # [THÊM] DOI do arXiv cấp có ID tường minh, khác với đoạn số trong DOI tạp chí.
        elif arxiv_doi_match := re.fullmatch(rf"10\.48550/arxiv\.({ARXIV_ID_PATTERN})", doi or "", re.I):
            arxiv_id = arxiv_doi_match.group(1)
        elif arxiv_match:
            arxiv_id = arxiv_match.group(1)

    if not title:
        notes.append("title_not_found")
    if not authors:
        notes.append("authors_not_confidently_parsed")

    meta.update({"doi": doi, "url": url})
    if pre_entry_type and pre_entry_type.lower() in {
        "article", "book", "inproceedings", "incollection", "phdthesis", "mastersthesis", "techreport", "manual", "misc"
    }:
        entry_type = pre_entry_type.lower()
        reason = "extracted from structured source (amsrefs/bibtex)"
    else:
        entry_type, reason = classify_reference(text, meta)

    # Publisher
    publisher = extra.get("publisher") or _extract_publisher(text, entry_type)
    if publisher:
        extra["publisher"] = publisher

    # Address và edition
    address = extra.get("address") or _extract_address(text)
    edition = extra.get("edition") or _extract_edition(text)
    if address:
        extra["address"] = address
    if edition:
        extra["edition"] = edition

    if erratum:
        extra.setdefault("note", erratum)
    extra = {k: v for k, v in extra.items() if v}

    return {
        "citation_key": raw_reference.get("citation_key"),
        "entry_type": entry_type,
        "entry_type_reason": reason,
        "title": title,
        "venue": venue,
        "authors": authors,
        "author_text": author_text,
        "year": year,
        "doi": doi,
        "arxiv_id": arxiv_id,
        **eprint_fields,
        "url": url,
        "address": address,
        "edition": edition,
        "raw_content": original_raw,
        "source_file": raw_reference.get("source_file"),
        "parse_notes": notes,
        **extra,
    }
