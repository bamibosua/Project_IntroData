"""Report missing or suspicious fields before the reference is deduplicated."""
from __future__ import annotations

import re

from .reference_normalizer import normalize_text
from .reference_parser import QUOTED_TITLE_RE, looks_like_author_list


def reference_field_issues(ref: dict) -> dict[str, list[str]]:
    # DOI, arXiv ID, volume and pages are optional in the source bibliography.
    missing = [field for field in ("title", "authors", "year") if not ref.get(field)]
    if ref.get("entry_type") in {"inproceedings", "incollection"} and not (ref.get("booktitle") or ref.get("venue")):
        missing.append("booktitle")
    suspicious: list[str] = []
    title = ref.get("title") or ""
    author = ref.get("author_text") or ""
    raw = ref.get("raw_content") or ""
    quoted = QUOTED_TITLE_RE.search(raw)
    if title and (
        (author and normalize_text(title) == normalize_text(author))
        or (re.search(r"\b[A-Z]\.\s*[A-Z]|^and\s+", title) and looks_like_author_list(title))
    ):
        suspicious.append("title_looks_like_authors")
    if author and (QUOTED_TITLE_RE.search(author) or (
        title and len(title.split()) >= 3 and normalize_text(title) in normalize_text(author)
    )):
        suspicious.append("title_in_authors")
    if quoted and (title_quote := QUOTED_TITLE_RE.search(title)):
        prefix = title[:title_quote.start()].strip(" ,;:.")
        suffix = title[title_quote.end():].strip(" ,;:.")
        # Embedded quotations can be part of a title, for example a quoted term.
        if not suffix and (not prefix or looks_like_author_list(prefix)):
            suspicious.append("title_contains_quote_boundaries")
    for field, value in (("title", title), ("authors", author)):
        if (len(value) - len(value.rstrip("\\"))) % 2:
            suspicious.append(f"unfinished_latex_{field}")
    for field in ("journal", "booktitle"):
        venue = ref.get(field) or ""
        if re.match(r"^(?:\\?(?:emph|textit)(?:\b|(?=[A-Z]))|(?i:et\s+al\.?)$)", venue):
            suspicious.append(f"invalid_{field}")
    pages, year = str(ref.get("pages") or ""), str(ref.get("year") or "")
    if pages == year and year and re.search(rf"\(\s*{re.escape(year)}\s*\)", raw):
        suspicious.append("year_in_pages")
    return {"missing": missing, "suspicious": suspicious}
