"""Structured LaTeX, macro, AAS, REVTEX, and block bibitem parsers."""
from __future__ import annotations

import re
from typing import Any

from .reference_parser_helpers import (
    ARXIV_ID_PATTERN,
    BOLD_VOLUME_RE,
    DOI_RE,
    URL_RE,
    VENUE_RE,
    YEAR_RE,
    _ARTICLE_NUMBER,
    _BLOCK_INSTITUTIONAL_AUTHOR,
    _BLOCK_MONTH,
    _BLOCK_ORGANIZATION,
    _MANUAL_PAGES,
    _MANUAL_VOLUME,
    _MANUAL_YEAR,
    _PAGE_LABEL,
    _PAGE_RANGE,
    _PROSE_INDICATOR,
    _PROSE_VENUE,
    _PUBLISHERS,
    _author_prefix,
    _author_year_title,
    _extract_address,
    _extract_edition,
    _extract_publisher,
    _extract_venue,
    _extract_vol_pages,
    _find_cmd_args,
    _inverted_author_prefix,
    _leading_italic_group,
    _leading_italic_span,
    _manual_author_prefix,
    _plain_journal_fields,
    _prose_authors,
    _read_group,
    _split_author_names,
    _strip_latex_markup,
    _unquoted_author_title,
    looks_like_author_list,
)


def _format_revtex_author(value: str) -> str:
    """\\bibfnamefont {A.~A.}\\ \\bibnamefont {Starobinsky} -> 'Starobinsky, A. A.'"""
    first = " ".join(_strip_latex_markup(x) for x in _find_cmd_args(value, "bibfnamefont"))
    last = " ".join(_strip_latex_markup(x) for x in _find_cmd_args(value, "bibnamefont"))
    if last:
        return f"{last}, {first}".strip(", ")
    return _strip_latex_markup(value)  # collaboration / tổ chức

# [SỬA] Dùng lại bibinfo đã đọc. Các trường eprint được xử lý chung trong parse_reference.
def _parse_revtex(fields: dict[str, list[str]]) -> dict[str, Any] | None:
    if not fields:
        return None

    def one(name):
        vals = fields.get(name)
        return _strip_latex_markup(vals[0]).strip(" .,:;") if vals else None

    authors = [_format_revtex_author(v) for v in fields.get("author", [])]
    year_raw = one("year")
    year_m = YEAR_RE.search(year_raw or "")
    return {
        "authors": [a for a in authors if a],
        "title": one("title"),
        "journal": one("journal"),
        "booktitle": one("booktitle"),
        "publisher": one("publisher"),
        "volume": one("volume"),
        "number": one("number"),
        "pages": one("pages"),
        "year": int(year_m.group(0)) if year_m else None,
    }

# ---------------------------------------------------------------------------
# Helpers cho bibitem kiểu plain / viết tay
# ---------------------------------------------------------------------------
# [THÊM] Danh mục AASTeX có thể chỉ ghi tác giả, năm, journal, tập và trang.

# AAS names are documented in the AASTeX author guide, section 2.14.5.
_AAS_JOURNALS = {
    "aap": "Astronomy & Astrophysics",
    "aapr": "The Astronomy and Astrophysics Review",
    "aaps": "Astronomy & Astrophysics Supplement Series",
    "aj": "The Astronomical Journal",
    "apj": "The Astrophysical Journal",
    "apjl": "The Astrophysical Journal Letters",
    "apjs": "The Astrophysical Journal Supplement Series",
    "araa": "Annual Review of Astronomy and Astrophysics",
    "mnras": "Monthly Notices of the Royal Astronomical Society",
    "pasa": "Publications of the Astronomical Society of Australia",
    "pasp": "Publications of the Astronomical Society of the Pacific",
}

_AAS_REFERENCE_RE = re.compile(
    r"(?P<author_block>.+?)[\s~]+(?P<year>(?:18|19|20)\d{2})[a-z]?"
    r"(?:\s*\{?\\natexlab\s*\{[a-z]\}\}?)?\s*,\s*(?P<publication>.+)",
    re.IGNORECASE | re.DOTALL,
)

_AAS_AUTHOR = r"[^\s,][^,]*,\s*(?:[A-Z][.\s-]*){1,8}"

_AAS_AUTHOR_LIST_RE = re.compile(
    rf"{_AAS_AUTHOR}(?:,\s*{_AAS_AUTHOR})*(?:,\s*et\s+al\.?)?,?"
)

_AAS_JOURNAL_COMMAND = re.compile(r"\{?\s*\\([a-z]+)\s*(?:\{\s*\})?\s*\}?", re.I)

_AAS_PAGES = r"[A-Za-z]?\d+(?:\s*[-\u2013\u2014]+\s*[A-Za-z]?\d+)?"

_AAS_JOURNAL_PARTS = re.compile(
    rf"(?P<journal>[^,]+)\s*,\s*(?P<volume>\d+)\s*,\s*(?P<pages>{_AAS_PAGES})"
)

_AAS_EXTRA = re.compile(r",\s*(?=\\(?:dodoi|doi|doarXiv|doeprint|uri|url|href)\b|(?:doi\s*:)?\s*10\.\d{4,9}/)", re.I)

_AAS_CONFERENCE_RE = re.compile(
    rf"in\s+(?P<series>[^,]+),\s*vol(?:ume)?\.?\s*(?P<volume>\d+),\s*(?P<booktitle>.+?),"
    rf"\s*ed(?:s)?\.?\s+(?P<editor>.+),\s*(?P<pages>{_AAS_PAGES})",
    re.IGNORECASE | re.DOTALL,
)

def _parse_aas_journal_reference(raw: str, *, aas_bibliography: bool = False) -> dict[str, Any] | None:
    match = _AAS_REFERENCE_RE.fullmatch(re.sub(r"(?<!\\)%[^\n]*", "", raw).strip())
    if not match:
        return None

    author_text = re.sub(r"\s+,", ",", _strip_latex_markup(match["author_block"])).strip(" ,")
    repeated = bool(re.fullmatch(r"-{3,}\.?", author_text))
    authors, remaining = _inverted_author_prefix(author_text)
    # Preserve the legacy match for initials printed without dots.
    if not repeated and (not authors or remaining):
        if not _AAS_AUTHOR_LIST_RE.fullmatch(author_text):
            return None
        authors = [author_text]
    fields: dict[str, Any] = {
        "authors": authors, "year": int(match["year"]), "repeated_authors": repeated,
    }

    publication = match["publication"]
    details = _AAS_EXTRA.split(publication, maxsplit=1)[0].strip().rstrip(".")
    aas_style = aas_bibliography or bool(re.search(r"\\(?:dodoi|doarXiv|doeprint)\b", publication, re.I))
    if preprint := re.fullmatch(rf"arXiv\s+e-prints\s*,\s*arXiv\s*:\s*({ARXIV_ID_PATTERN})", details, re.I):
        return {**fields, "entry_type": "misc", "journal": "arXiv e-prints", "arxiv_id": preprint[1]}

    journal_parts = _AAS_JOURNAL_PARTS.fullmatch(details)
    venue = journal_parts["journal"].strip() if journal_parts else details
    command = _AAS_JOURNAL_COMMAND.fullmatch(venue)
    if command and (journal := _AAS_JOURNALS.get(command[1].casefold())):
        if journal_parts or _AAS_EXTRA.search(publication):
            fields.update(entry_type="article", journal=journal)
    elif journal_parts and aas_style and not command and not re.match(r"(?i)^in\b", venue):
        # AAS prints some journals literally, with the same volume/page slots as macros.
        journal = _strip_latex_markup(venue)
        if journal and not re.search(r"\b(?:arxiv|doi)\b", journal, re.I):
            fields.update(entry_type="article", journal=journal)

    if fields.get("journal"):
        if journal_parts:
            fields.update(volume=journal_parts["volume"], pages=journal_parts["pages"])
        return fields

    report = re.fullmatch(r"(?P<name>.+\breport)\s+(?P<number>\d+(?:-\d+)?)", _strip_latex_markup(details), re.I)
    if aas_style and report:
        return {**fields, "entry_type": "techreport", "number": report["number"], "note": report["name"]}

    if aas_style and (conference := _AAS_CONFERENCE_RE.fullmatch(_strip_latex_markup(details))):
        editors = " and ".join(_split_author_names(conference["editor"]))
        return {
            **fields, "entry_type": "inproceedings", "series": conference["series"].strip(),
            "booktitle": conference["booktitle"].strip(), "editor": editors,
            "volume": conference["volume"], "pages": conference["pages"],
        }

    # In this style a complete braced standalone title can be printed before the DOI.
    if aas_style and _AAS_EXTRA.search(publication) and (title := _read_group(details, 0)):
        if title[1] == len(details) and (name := _strip_latex_markup(title[0])):
            return {**fields, "entry_type": "misc", "title": name}
    return None

def _parse_title_first_list_reference(raw: str) -> dict[str, Any] | None:
    # The list style puts the title on its own line, followed by names and a
    # structured journal tail. Require both boundaries before taking any field.
    first_line, _, remaining = raw.strip().partition("\n")
    title = _strip_latex_markup(first_line).strip(" ,;:")
    if not first_line.rstrip().endswith(",") or len(title.split()) < 3 or looks_like_author_list(title):
        return None
    body = _strip_latex_markup(remaining)
    for separator in re.finditer(r",\s+", body):
        names = body[:separator.start()]
        if not looks_like_author_list(names):
            continue
        publication = _plain_journal_fields(body[separator.end():])
        if publication:
            authors = _split_author_names(names)
            return {"title": title, "authors": authors, **publication}
    return None

def _parse_physics_astronomy_ref(raw: str) -> dict[str, Any] | None:
    volume = BOLD_VOLUME_RE.search(raw)
    if not volume:
        return None

    # In this layout the last italic group before the volume marks the venue.
    italic_venues = [
        m for m in VENUE_RE.finditer(raw, 0, volume.start())
        if _strip_latex_markup(m[1] or m[2]).strip(" .,").casefold() != "et al"
    ]
    if italic_venues:
        before_venue = italic_venues[-1].start()
    else:
        comma = raw.rfind(",", 0, volume.start())
        if comma < 0:
            return None
        before_venue = comma + 1
    prefix = _strip_latex_markup(raw[:before_venue])
    authors, title = _unquoted_author_title(prefix)
    return _parse_separated_reference(authors, title, raw[before_venue:])

_PERIODICAL_NAME = re.compile(
    r"\b(?:journal|transactions|letters|annals|reviews)\b|\b(?:j|trans|lett|rev|proc|ann)\.",
    re.I,
)

_PARENTHESIZED_BOOK_TAIL = re.compile(
    rf"^\(\s*(?P<publisher>[^,()]+),\s*(?P<address>[^,()]+(?:,\s*[^,()]+)?),"
    rf"\s*(?P<year>{_MANUAL_YEAR})\s*\)"
    r"(?:\s*,\s*(?P<chapter>(?:chap\.?|chapter)\s+[\w-]+))?[.\s]*$",
    re.I,
)

_BOOK_IMPRINT = re.compile(r"\b(?:press|publishing|publishers|verlag|editions)\b", re.I)

_BOOK_SERIES_IMPRINT = re.compile(
    rf"^(?:(?P<edition>[^,;]+)\s*[,;]\s*)?(?P<series>[^,;]+)\s*[,;]\s*"
    rf"vol(?:ume)?\.?\s*(?P<volume>{_MANUAL_VOLUME})\s*[,;]\s*"
    rf"(?P<publisher>[^,;]+)\s*[,;]\s*(?P<year>{_MANUAL_YEAR})[.\s]*$",
    re.I,
)

def _parenthesized_book_publication(text: str) -> dict[str, Any]:
    # With a marked title, the separate imprint/place/year tuple identifies a book.
    match = _PARENTHESIZED_BOOK_TAIL.fullmatch(text)
    if not match:
        return {}
    publisher = match["publisher"].strip()
    chapter = match["chapter"]
    if not (chapter or _extract_publisher(publisher, "book") or _BOOK_IMPRINT.search(publisher)):
        return {}
    return {
        "entry_type": "book", "publisher": publisher,
        "address": match["address"].strip(), "year": int(match["year"]),
        "note": chapter,
    }

def _book_imprint_fields(text: str) -> dict[str, Any]:
    # Only anchor unmarked titles at an explicit imprint plus a closing year.
    date = re.search(rf"\b({_MANUAL_YEAR})\s*\)?[.\s]*$", text)
    if not date:
        return {}
    imprint = text[:date.start()].strip(" ,().")
    for pattern, publisher in _PUBLISHERS.items():
        match = re.match(rf"(?:{pattern})\b", imprint, re.I)
        if match:
            fields = {"entry_type": "book", "publisher": publisher, "year": int(date[1])}
            if address := _extract_address(imprint[match.end():]):
                fields["address"] = address
            if edition := _extract_edition(imprint):
                fields["edition"] = edition
            return fields
    return {}

def _marked_book_publication(text: str) -> dict[str, Any]:
    # A series and an explicit volume can precede a named publisher and year.
    if imprint := _BOOK_SERIES_IMPRINT.fullmatch(text):
        publisher = imprint["publisher"].strip()
        edition = _extract_edition(imprint["edition"] or "")
        if (not imprint["edition"] or edition) and (
            _extract_publisher(publisher, "book") or _BOOK_IMPRINT.search(publisher)
        ):
            return {
                "entry_type": "book", "publisher": publisher, "year": int(imprint["year"]),
                "series": imprint["series"].strip(), "volume": imprint["volume"], "edition": edition,
            }
    # A marked title can be followed by a series, imprint, place, year and pages.
    clean = re.split(r"\bISBN\s*:", text, maxsplit=1, flags=re.I)[0].strip(" ,.;")
    year_and_pages = re.search(
        rf"[,;]\s*(?P<year>{_MANUAL_YEAR})(?:\s*[,;]\s*(?P<pages>{_PAGE_RANGE}))?$", clean,
    )
    if year_and_pages:
        imprint = clean[:year_and_pages.start()]
        for pattern, _ in _PUBLISHERS.items():
            publisher = re.search(rf"\b(?:{pattern})\b", imprint, re.I)
            if not publisher:
                continue
            book = {
                "entry_type": "book", "publisher": publisher[0],
                "year": int(year_and_pages["year"]), "pages": year_and_pages["pages"],
                "address": imprint[publisher.end():].strip(" ,;"),
            }
            series = imprint[:publisher.start()].strip(" ,;")
            if volume := re.fullmatch(r"(.+?)[,;]\s*(?:vol(?:ume)?\.?\s*)?(\d+)", series, re.I):
                book.update(series=volume[1].strip(" ,;"), volume=volume[2])
            return book
    if book := _parenthesized_book_publication(text):
        return book
    for opening in re.finditer(r"\(", text):
        if book := _book_imprint_fields(text[opening.start():]):
            if edition := _extract_edition(text):
                book["edition"] = edition
            return book
    # A separate year after a City: Imprint block is common for edited books.
    edited = re.search(rf"\((?P<address>[^():]+):\s*(?P<publisher>[^()]+)\)\s*\((?P<year>{_MANUAL_YEAR})\)[.\s]*$", text)
    if edited and _extract_address(edited["address"]):
        return {
            "entry_type": "book", "year": int(edited["year"]),
            "publisher": edited["publisher"].strip(), "address": edited["address"].strip(),
        }
    return {}

def _has_publication_tail(raw: str) -> bool:
    text = _strip_latex_markup(raw)
    if not YEAR_RE.search(text):
        return False
    # A name plus a publication marker distinguishes a title group from a venue group.
    return bool(
        _plain_journal_fields(text)
        or _marked_book_publication(text)
        or _extract_publisher(text, "book")
        or (
            re.match(r"\(?[A-Z]", text)
            and (_PERIODICAL_NAME.search(text) or BOLD_VOLUME_RE.search(raw))
        )
    )

_NEWBLOCK = re.compile(r"\\newblock\b")

_BLOCK_YEAR = r"(?<![\w.])(?:1[5-9]|20)\d{2}"

_BLOCK_MONTH_YEAR = rf"\b{_BLOCK_MONTH}\s+(?:\d{{1,2}}\s+)?(?P<year>{_BLOCK_YEAR})"

_BLOCK_DATE = re.compile(rf"(?:{_BLOCK_MONTH_YEAR}|(?P<year_only>{_BLOCK_YEAR}))[.\s]*$", re.I)

_BLOCK_DATE_IN_TEXT = re.compile(_BLOCK_MONTH_YEAR, re.I)

_BLOCK_ISSUE = r"[A-Za-z]?\d+(?:\s*[-\u2013\u2014,]+\s*[A-Za-z]?\d+)*"

_BLOCK_LOCATOR = re.compile(
    rf"(?P<volume>{_MANUAL_VOLUME})(?:\s*\((?P<number>{_BLOCK_ISSUE})\))?\s*:\s*"
    rf"(?P<pages>{_PAGE_RANGE}|[A-Za-z]*\d+(?:[A-Za-z]\d+)?(?:,\d{{3}})*)(?=\s*[,.\s]|$)"
)

_BLOCK_VOLUME_ONLY = re.compile(
    rf"(?P<volume>{_MANUAL_VOLUME})(?:\s*\((?P<number>{_BLOCK_ISSUE})\))?\s*,\s*"
    rf"(?:{_BLOCK_MONTH}\s+)?{_BLOCK_YEAR}[.\s]*$",
    re.I,
)

_BLOCK_BOOK_VOLUME = re.compile(rf",\s*volume\s+({_MANUAL_VOLUME})[.\s]*$", re.I)

_CONTAINER_PREFIX = re.compile(r"^in\s+(?:proc(?:eedings)?\.?\s+(?:of\s+)?)?", re.I)

_CONFERENCE_VENUE = re.compile(r"\b(?:conference|conf\.|workshop|symposium|symp\.)", re.I)

_EDITOR_PREFIX = re.compile(r"(?P<editors>.+?),\s*editors?,\s*", re.I)

_CONTAINER_ADDRESS = re.compile(
    rf",\s*(?P<address>[^\d,\s][^\d,]*(?:,\s*[^\d,\s][^\d,]*)+?),\s*(?:{_BLOCK_MONTH}\s+)?{_BLOCK_YEAR}[.\s]*$",
    re.I,
)

_IMPRINT_END = re.compile(rf"(?P<publisher>[^.,;]+),\s*{_BLOCK_YEAR}[.\s]*$")

_YEAR_BEFORE_PAGES = re.compile(rf"(?P<year>{_BLOCK_YEAR})(?=\s*,\s*(?:pp?\.|pages)\s)", re.I)

_BLOCK_NON_TITLE = re.compile(
    r"^(?:URL\b|DOI\b|ISBN\b|ISSN\b|arXiv\b|https?://|accessed\b|retrieved\b)",
    re.I,
)

_BLOCK_NOTE = re.compile(
    r"^(?:accessed\b|retrieved\b|original\b|single[- ]page\b|(?:c(?:a)?\.\s*)?\d+\s+BCE\b)", re.I,
)

_BLOCK_MEDIA = re.compile(r"^(?:motion picture|film|documentary|tv episode|podcast episode)\b", re.I)

_BLOCK_CODE = re.compile(
    rf"^(?P<title>.+?\bcode of (?:ethics|conduct))\s*(?:\({_MANUAL_YEAR}\))?"
    rf"(?:,\s*(?P<section>section\s+.+?))?,\s*(?P<year>{_MANUAL_YEAR})\.?$", re.I,
)

def _block_authors(raw_text: str, label: str) -> dict[str, Any]:
    raw = raw_text.rstrip(" .")
    group = _read_group(raw, 0)
    if group and group[1] == len(raw):
        name = _strip_latex_markup(group[0])
        return {"authors": [name], "author_text": "{" + name + "}"} if name else {}

    # Keep terminal initials intact while reading "Family, I." names.
    plain = _strip_latex_markup(raw_text)
    inverted, remainder = _inverted_author_prefix(plain)
    if inverted and not remainder:
        return {"authors": inverted}

    plain = plain.rstrip(". ")
    more = re.search(r"(?:,?\s+)et\s+al\.?$", plain, re.I)
    names = plain[:more.start()] if more else plain
    authors = _split_author_names(names)
    # plainnat may drop the dot after a first initial (e.g. "A Desmarais").
    validated_names = re.sub(r"(^|,\s*|\band\s+)([A-Z])(?=\s)", r"\1\2.", names)
    if looks_like_author_list(validated_names):
        return {"authors": authors + (["others"] if more else [])}
    if authors and all(
        _BLOCK_INSTITUTIONAL_AUTHOR.search(name)
        or re.search(r"\b(?:council|department|ministry)\s+of\s+", name, re.I)
        for name in authors
    ):
        return {"authors": authors, "author_text": " and ".join("{" + name + "}" for name in authors)}

    # A repeated author label can disambiguate a mononym or account name.
    seed = _strip_latex_markup(label.partition("(")[0]).strip(" .")
    mononym = plain.rstrip(".")
    if re.fullmatch(r"[\w.-]+", mononym) and seed.casefold() == mononym.casefold():
        return {"authors": [mononym]}
    return {}

def _block_title_and_year(raw: str) -> tuple[str, int | None]:
    text = _strip_latex_markup(raw)
    comma = re.search(r",\s*(?=" + _BLOCK_DATE.pattern + ")", text, re.I)
    if not comma:
        return _author_year_title(text), None
    date = _BLOCK_DATE.fullmatch(text[comma.end():])
    year = (date["year"] or date["year_only"]) if date else None
    return _author_year_title(text[:comma.start()]), int(year) if year else None

def _block_container(raw: str) -> dict[str, Any]:
    prefix = _CONTAINER_PREFIX.match(raw)
    if not prefix:
        return {}
    body = raw[prefix.end():]
    editor = _EDITOR_PREFIX.match(body) if not _leading_italic_span(body) else None
    if editor:
        body = body[editor.end():]
    italic = _leading_italic_span(body)
    if not italic:
        return {}
    container, end = italic
    fields = _container_fields(container, _strip_latex_markup(body[end:]))
    if editor:
        fields["editor"] = _strip_latex_markup(editor["editors"])
    return fields

def _container_fields(container: str, tail: str) -> dict[str, Any]:
    # A marked container can be a conference or the book containing a chapter.
    fields: dict[str, Any] = {"booktitle": container, "entry_type": "inproceedings"}
    if locator := _PAGE_LABEL.search(tail):
        fields["pages"] = locator[1]
    if date := _BLOCK_DATE.search(tail) or _YEAR_BEFORE_PAGES.search(tail):
        fields["year"] = int(date["year"] or date.groupdict().get("year_only"))
    if address := _CONTAINER_ADDRESS.fullmatch(tail):
        fields["address"] = address[1].strip()
    if not _CONFERENCE_VENUE.search(container) and (imprint := _IMPRINT_END.search(tail)):
        publisher = imprint["publisher"].strip()
        if _extract_publisher(publisher, "book"):
            fields.update(entry_type="incollection", publisher=publisher)
    return fields

def _block_publication(blocks: list[str]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    notes = []
    for raw in blocks:
        cleaned = _strip_latex_markup(raw)
        if _BLOCK_NOTE.match(cleaned):
            notes.append(cleaned.rstrip(". "))
            continue

        # Dates in URLs/DOIs and "accessed" notes are independent of publication.
        dated = DOI_RE.sub("", URL_RE.sub("", cleaned)).rstrip(" .,:;")
        date = _BLOCK_DATE.search(dated)
        if date:
            fields.setdefault("year", int(date["year"] or date["year_only"]))
        if _CONTAINER_PREFIX.match(raw):
            if container := _block_container(raw):
                fields.update(container)
            elif not date and (embedded_date := _BLOCK_DATE_IN_TEXT.search(dated)):
                fields.setdefault("year", int(embedded_date["year"]))
            continue

        if italic := _leading_italic_span(raw):
            venue, end = italic
            tail = _strip_latex_markup(raw[end:]).lstrip(" ,")
            fields.update(journal=venue, entry_type="article")
            fields.update(_extract_vol_pages(tail))
            # Read locators after the venue. The issue may list multiple numbers.
            locator = _BLOCK_LOCATOR.match(tail) or _BLOCK_VOLUME_ONLY.fullmatch(tail)
            if locator:
                fields.update({name: value for name, value in locator.groupdict().items() if value})
        elif report := re.match(r"technical report,\s*(.+?)(?:,\s*" + _BLOCK_DATE.pattern + r")?$", cleaned.rstrip("."), re.I):
            fields.update(entry_type="techreport", institution=report[1])
        elif date and (_extract_publisher(cleaned, "book") or _BOOK_IMPRINT.search(cleaned)):
            imprint = cleaned[:date.start()].strip(" ,.;:")
            publisher, separator, address = imprint.partition(",")
            fields.update(entry_type="book", publisher=publisher)
            if edition := _extract_edition(address):
                fields["edition"] = edition
            elif separator:
                fields["address"] = address.strip(" ,.;:")
        elif _BLOCK_MEDIA.match(cleaned):
            notes.append(cleaned.rstrip(". "))

    if notes:
        fields["note"] = ". ".join(notes) + "."
    return fields

def _parse_bibliography_blocks(data: tuple[str, str]) -> dict[str, Any] | None:
    raw, label = data
    blocks = [part.strip() for part in _NEWBLOCK.split(raw) if part.strip()]
    if len(blocks) == 1:
        # A standalone braced title with its own date (e.g. a court citation).
        group = _read_group(raw, 0)
        if group and (date := re.fullmatch(rf"\s*,\s*({_MANUAL_YEAR})[.\s]*", raw[group[1]:])):
            title = _strip_latex_markup(group[0])
            if title:
                return {"title": title, "year": int(date[1]), "entry_type": "misc"}
        code = _BLOCK_CODE.fullmatch(_strip_latex_markup(raw))
        if code:
            return {"title": code["title"], "year": int(code["year"]), "note": code["section"], "entry_type": "misc"}
        return None
    if not blocks:
        return None

    first, second = blocks[:2]
    first_title = _leading_italic_group(first)
    media = _BLOCK_MEDIA.match(_strip_latex_markup(second))
    # A film or manual can put its title first. Use the explicit type or
    # corporate imprint in the second block to identify the layout.
    if media or (first_title and _BLOCK_ORGANIZATION.search(_strip_latex_markup(second))):
        fields = _block_publication(blocks[1:])
        if media:
            credits = [_strip_latex_markup(block).rstrip(". ") for block in blocks[2:] if re.match(r"^[A-Z]{2,3}:", block)]
            if credits:
                fields["note"] = " ".join(filter(None, (fields.get("note"), ". ".join(credits) + ".")))
            return {"title": first_title or _author_year_title(_strip_latex_markup(first)), **fields, "entry_type": "misc"}
        imprint, _, _ = _strip_latex_markup(second).partition(",")
        return {"title": first_title, "publisher": imprint, **fields, "entry_type": "manual"}

    authors = _block_authors(first, label)
    if not authors:
        return None
    title, date = _block_title_and_year(second)
    # Some styles print only author followed by the journal/volume block.
    # Treat that block as publication data when it contains a locator or is a URL etc.
    starts_container = _block_container(second)
    journal_block = False
    if italic := _leading_italic_span(second):
        venue, end = italic
        tail = _strip_latex_markup(second[end:]).lstrip(" ,")
        journal_block = bool(
            _BLOCK_LOCATOR.match(tail) or _BLOCK_VOLUME_ONLY.fullmatch(tail)
            or (_BLOCK_DATE.fullmatch(tail) and _PERIODICAL_NAME.search(venue))
        )
    if not title or _BLOCK_NON_TITLE.match(title) or starts_container or journal_block:
        return {**authors, **_block_publication(blocks[1:])}
    fields = _block_publication(blocks[2:])
    if fields.get("entry_type") == "book" and (marked_title := _leading_italic_span(second)):
        book_title, end = marked_title
        if volume := _BLOCK_BOOK_VOLUME.fullmatch(_strip_latex_markup(second[end:])):
            title = book_title
            fields["volume"] = volume[1]
    if date:
        fields.setdefault("year", date)
    if "year" not in fields and (label_date := re.search(rf"\(({_BLOCK_YEAR})\)", label)):
        # Natbib's explicit parenthesized label can supply a year omitted in prose.
        fields["year"] = int(label_date[1])
    return {**authors, "title": title, **fields}

_MARKED_YEAR_LOCATOR = re.compile(
    rf"\s*[,;]\s*(?P<year>{_MANUAL_YEAR})\s*[,;]\s*"
    rf"(?:vol(?:ume)?\.?\s*)?(?P<volume>{_MANUAL_VOLUME})"
    rf"(?:\s*\((?P<number>{_BLOCK_ISSUE})\))?\s*[:,;]\s*"
    rf"(?:{_ARTICLE_NUMBER}|pp?\.?\s*)?(?P<pages>{_MANUAL_PAGES})[.\s]*$",
    re.I,
)

def _parse_marked_year_locator(raw: str) -> dict[str, Any] | None:
    # A marked journal followed by year, volume and locator fixes the end of the title.
    for marker in _PROSE_VENUE.finditer(raw):
        italic = _leading_italic_span(raw[marker.start():])
        if not italic:
            continue
        journal, offset = italic
        suffix = _strip_latex_markup(raw[marker.start() + offset:])
        suffix = _PROSE_INDICATOR.split(suffix, maxsplit=1)[0]
        publication = _MARKED_YEAR_LOCATOR.fullmatch(suffix)
        if not journal or not publication:
            continue
        prefix = _strip_latex_markup(raw[:marker.start()]).rstrip(" ,;")
        # Initials constrain the author span when the title itself contains commas.
        authors, title = _manual_author_prefix(prefix, require_initials=True)
        if authors and title:
            return {
                "entry_type": "article", "authors": authors, "title": _author_year_title(title),
                "journal": journal, "year": int(publication["year"]), "volume": publication["volume"],
                "number": publication["number"], "pages": publication["pages"],
            }
    return None

_MARKED_PREPRINT_ID = re.compile(
    rf"^(?:\{{\s*\\(?:tt|sf)\s+)?arXiv\s*:\s*{ARXIV_ID_PATTERN}\s*\}}?",
    re.I,
)

def _parse_marked_reference(raw: str) -> dict[str, Any] | None:
    # A braced or emphasized group may be the title when followed by publication data.
    for match in re.finditer(
        r"[,;:]\s*(?=\{)|\\(?:emph|textit)\s*(?=\{)|\\href\s*\{[^{}]*\}\s*(?=\{)"
        r"|(?=\{\s*\\(?:em|it|sl)\b)",
        raw,
    ):
        group = _read_group(raw, match.end())
        if not group:
            continue
        candidate, end = group
        title = _strip_latex_markup(candidate).strip(" *.,;:")
        prefix = raw[:match.start()]
        suffix = raw[end:].lstrip(" ,.;:\t\n")
        names = _strip_latex_markup(prefix).strip(" ,;:")
        authors = _prose_authors(names).get("authors")
        if not authors or not title or title.casefold().rstrip(".") == "et al" or re.search(r"\\(?:bf|textbf)\b", candidate):
            continue
        marked = match[0].startswith((r"\emph", r"\textit", r"\href")) or bool(
            re.match(r"\s*\\(?:em|it|sl)\b", candidate)
        )
        preprint = _MARKED_PREPRINT_ID.match(suffix)
        publication = suffix
        if preprint and marked:
            publication = suffix[preprint.end():].lstrip(" .,:;")
            publication = re.sub(rf"^{_PAGE_RANGE}\s*,\s*(?=[A-Z])", "", publication)
        # A subsequent journal/imprint separates the marked title from a marked venue.
        if len(title.split()) >= 2 and _has_publication_tail(publication.partition(r"\newblock")[0]):
            parsed = _parse_separated_reference(prefix, title, publication)
            parsed.update(authors=authors, author_text=None)
            return parsed
        if marked and (not suffix or preprint or re.fullmatch(rf"{_PAGE_RANGE}[.\s]*", suffix)):
            # A preprint or standalone title can legitimately omit the year.
            result = {"title": title, "authors": authors}
            trailing = _strip_latex_markup(publication).strip(" .,:;")
            if re.fullmatch(_PAGE_RANGE, trailing):
                result["pages"] = trailing
            elif trailing:
                result["note"] = trailing
            return result
    return None

def _parse_separated_reference(prefix: str, title: str | None, suffix: str) -> dict[str, Any]:
    prefix = _strip_latex_markup(prefix).strip(" ,:;")
    publication = re.split(r"\n[ \t]*(?:doi|arXiv)\s*:", suffix, maxsplit=1, flags=re.I)[0]
    publication_text = _strip_latex_markup(publication)
    # Publications can have a four-digit issue before the final parenthesized year.
    date_text = DOI_RE.sub("", URL_RE.sub("", publication_text))
    parenthesized_years = re.findall(r"\(((?:19|20)\d{2})\)", date_text)
    terminal_year = re.search(r"\b((?:19|20)\d{2})[.,; \t]*$", date_text)
    author_year = re.search(r"\(((?:19|20)\d{2})\)[.,; \t]*$", prefix)
    year = int(parenthesized_years[-1]) if parenthesized_years else (
        int((terminal_year or author_year)[1]) if terminal_year or author_year else None
    )

    has_more_authors = re.search(r"\bet\s+al\.?$", prefix, re.I)
    if has_more_authors:
        prefix = prefix[:has_more_authors.start()].rstrip(" ,")
    author_text = _author_prefix(prefix)
    authors = _split_author_names(author_text) if author_text else []
    if authors and has_more_authors:
        authors.append("others")
    if book := _marked_book_publication(publication_text):
        return {"title": title, "authors": authors, **book}

    # IEEE marks the venue in italics. APS/INSPIRE often marks only the volume.
    details = _extract_vol_pages(publication_text)
    journal_fields = _plain_journal_fields(publication_text)
    if journal_fields:
        # Missing fields must leave room for the explicit bold-volume layout.
        # Keep the publication year already resolved from the full suffix.
        details.update({key: value for key, value in journal_fields.items() if key != "year" and value})
        year = year or journal_fields["year"]
        if not details.get("pages"):
            locator = re.search(rf"\)\s*(?:[,;]\s*)?(?:no\.?\s*\d+\s*,\s*)?"
                                rf"(?:{_ARTICLE_NUMBER})?(?P<pages>{_MANUAL_PAGES})", publication_text, re.I)
            if locator:
                details["pages"] = locator["pages"]
    publisher = _extract_publisher(publication_text, "book")
    bold_volume = BOLD_VOLUME_RE.search(publication)
    if bold_volume:
        details.setdefault("volume", bold_volume["volume"] or bold_volume["legacy_volume"])
        after_volume = _strip_latex_markup(publication[bold_volume.end():])
        # A year before an explicitly labelled issue is independent of that issue.
        after_volume = re.sub(
            rf"^[\s,]*\(({_MANUAL_YEAR})\)(?=\s*[,;]?\s*no\.?\s*\d)",
            "", after_volume, count=1, flags=re.I,
        )
        # (10) is an issue; (2024) is a year. Read pages only after the issue.
        issue_match = re.match(r"^\s*,?\s*(?:\((\d{1,4})\)|no\.?\s*(\d+))", after_volume, re.I)
        issue = bold_volume["number"] or bold_volume["legacy_number"]
        if issue_match:
            value = issue_match[1] or issue_match[2]
            # A bare four-digit parenthesis is a year when there is no later publication year.
            is_year = bool(issue_match[1] and YEAR_RE.fullmatch(value) and len(parenthesized_years) <= 1)
            if not is_year:
                issue = issue or value
                after_volume = after_volume[issue_match.end():]
        if issue:
            details.setdefault("number", issue)
        # Some journals place pages after the parenthesized publication year.
        after_volume = re.sub(r"^[\s,]*\((?:19|20)\d{2}\)", "", after_volume, count=1)
        if early := re.match(rf"^[\s,;]*({_MANUAL_YEAR})\s*[,;:]\s*({_MANUAL_PAGES})", after_volume):
            year = int(early[1])
            details["pages"] = early[2]
            after_volume = after_volume[early.end():]
        pages = re.match(
            r"^[\s,:\-]*(?:(?i:paper|article)\s+(?:(?i:no)\.?\s*)?)?"
            r"([A-Za-z]?\d+(?:\s*[-\u2013\u2014]+\s*[A-Za-z]?\d+)?)(?![\w]|\.\d)",
            after_volume,
        )
        if pages:
            details.setdefault("pages", pages[1])
    venue = _extract_venue(publication)
    if not venue and not journal_fields:
        plain_venue = re.match(r"([^,;]+?)(?:,\s*|\s+)\((?:19|20)\d{2}\)", publication_text)
        if plain_venue and _PERIODICAL_NAME.search(plain_venue[1]):
            venue = plain_venue[1].strip()
    if not venue and bold_volume:
        venue = _strip_latex_markup(publication[:bold_volume.start()]).strip(" ,:;") or None
    if not venue and details.get("volume"):
        venue = re.split(r"\bvol(?:ume)?\.?\s*\d", publication_text, maxsplit=1, flags=re.I)[0]
        venue = venue.strip(" ,:;") if venue != publication_text else None

    venue_fields = {}
    if publisher and not (venue or details.get("journal") or details.get("volume")):
        venue_fields["publisher"] = publisher
    if venue:
        conference = _CONFERENCE_VENUE.search(venue)
        container = _CONTAINER_PREFIX.match(publication_text)
        if conference or (container and not (_PERIODICAL_NAME.search(venue) or details.get("volume"))):
            venue_fields = {"booktitle": venue, "entry_type": "inproceedings"}
            for match in VENUE_RE.finditer(publication):
                if _strip_latex_markup(match[1] or match[2]).strip(" *,:;") == venue:
                    # A conference can print the year before its page range.
                    venue_fields.update(_container_fields(venue, _strip_latex_markup(publication[match.end():])))
                    break
            year = venue_fields.pop("year", year)
        else:
            venue_fields = {"journal": venue}
    return {
        "title": title or None,
        "authors": authors,
        "author_text": " and ".join(authors) if authors else None,
        "year": year,
        **venue_fields,
        **details,
    }

# ---------------------------------------------------------------------------
# Hàm chính
# ---------------------------------------------------------------------------
_BIB_MACRO_USE = re.compile(r"\\([A-Za-z]+)\s*(?=\{)")

_BARE_LEGACY_ARXIV = re.compile(r"(?<![/\w])([a-z][a-z.-]*/\d{7})(?:v\d+)?[.\s]*$", re.I)

def _bibliography_macro_calls(raw: str, definitions: dict):
    for marker in _BIB_MACRO_USE.finditer(raw):
        template = definitions.get(marker[1])
        if not template:
            continue
        args = []
        pos = marker.end()
        for _ in range(1 if "archive" in template else 3):
            part = _read_group(raw, pos)
            if not part:
                break
            value, pos = part
            args.append(value.strip())
        if "archive" in template and len(args) == 1 and re.fullmatch(r"\d{7}", args[0]):
            yield marker.start(), pos, {"arxiv_id": template["archive"] + "/" + args[0]}
        elif len(args) == 3:
            volume, pages, year = args
            year = template.get("century", "") + year
            if re.fullmatch(r"\d+", volume) and re.fullmatch(_MANUAL_PAGES, pages) and re.fullmatch(_MANUAL_YEAR, year):
                yield marker.start(), pos, {"journal": template["journal"], "volume": volume, "pages": pages, "year": int(year)}

def _parse_declared_citation(raw: str, definitions: dict) -> dict[str, Any] | None:
    calls = list(_bibliography_macro_calls(raw, definitions))
    if calls:
        start, end, fields = calls[0]
        prefix = _strip_latex_markup(raw[:start])
        if names := _author_prefix(prefix):
            tail = raw[end:]
            # Keep companion citations under the original key and record their full coordinates.
            for next_start, next_end, extra in reversed(calls[1:]):
                if "journal" in extra:
                    rendered = f"{extra['journal']} {extra['volume']}, {extra['pages']} ({extra['year']})"
                else:
                    rendered = extra["arxiv_id"]
                tail = tail[:next_start-end] + rendered + tail[next_end-end:]
            result = {"authors": _split_author_names(names), "entry_type": "article", **fields}
            if note := _strip_latex_markup(tail).strip(" ,.;:"):
                result["note"] = note
            return result
    # A title can precede a bare legacy arXiv ID in a comma-separated entry.
    text = _strip_latex_markup(raw)
    if identifier := _BARE_LEGACY_ARXIV.search(text):
        authors, title = _manual_author_prefix(text[:identifier.start()].rstrip(" ,;"))
        if authors and title:
            return {"authors": authors, "title": title, "arxiv_id": identifier[1], "entry_type": "article"}
    return None
