"""Manual, author-year, year-first, quoted, and prose bibitem parsers."""
from __future__ import annotations

import re
from typing import Any

from .reference_parser_helpers import (
    ARXIV_URL_RE,
    BOLD_VOLUME_RE,
    DOI_RE,
    EXPLICIT_ARXIV_RE,
    QUOTED_TITLE_RE,
    URL_RE,
    VENUE_RE,
    YEAR_RE,
    _AUTHOR_YEAR_INSTITUTION,
    _BLOCK_INSTITUTIONAL_AUTHOR,
    _BLOCK_MONTH,
    _COLLABORATION_BYLINE,
    _MANUAL_BOOK_SERIES,
    _MANUAL_FIELD_SEPARATOR,
    _MANUAL_INITIAL,
    _MANUAL_JOURNAL_END,
    _MANUAL_JOURNAL_WORD,
    _MANUAL_PAGES,
    _MANUAL_VENUE_ABBREVIATION,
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
    _extract_publisher,
    _inverted_author_prefix,
    _leading_italic_span,
    _manual_author_prefix,
    _prose_authors,
    _quoted_title,
    _read_group,
    _split_author_names,
    _strip_latex_markup,
    looks_like_author_list,
)
from .reference_parser_structured import (
    _block_container,
    _book_imprint_fields,
    _parenthesized_book_publication,
    _parse_separated_reference,
)


def _manual_journal_span(text: str) -> tuple[list[str], str, str | None]:
    # Find the venue against the publication tail before splitting title and
    # authors. A short title like "Deep Learning" can look like a full name.
    for boundary in _MANUAL_FIELD_SEPARATOR.finditer(text):
        journal = text[boundary.end():].strip(" *,;:")
        if not journal or not journal[0].isupper() or len(journal) > 130:
            continue
        main_name, comma, last_part = journal.partition(",")
        if comma and ("," in last_part or not re.fullmatch(r"[\w.-]{2,24}", main_name.strip())):
            continue  # Permit abbreviated venues such as "Invent, Math."
        candidate = last_part.strip() if comma else journal
        if not (_MANUAL_JOURNAL_WORD.search(candidate) or _MANUAL_VENUE_ABBREVIATION.match(candidate)):
            continue
        prefix = text[:boundary.start()].strip(" ,;:")
        # With a complete initial-based or explicitly joined author list, the
        # first journal boundary also works for references that omit the title.
        names = _prose_authors(prefix).get("authors", [])
        linked_last_name = re.search(r"\b(?:and\s+)[^,]+$|\s(?:\\&|&)\s+[^,]+$", prefix, re.I)
        if names and (all(_MANUAL_INITIAL.search(n) or n == "others" for n in names) or linked_last_name
                      or _COLLABORATION_BYLINE.fullmatch(prefix)):
            authors, title = names, ""
        else:
            authors, title = _manual_author_prefix(prefix)
            if not title or re.fullmatch(r"et\s+al\.?", title, re.I):
                continue
        if authors:
            journal = re.sub(r"\x60\x60(?=\S)", ' "', journal).replace("''", '"')
            return authors, title, journal
    # Without a clear venue delimiter, keep a single title span and leave the venue empty.
    authors, title = _manual_author_prefix(text)
    if authors and title and not _MANUAL_FIELD_SEPARATOR.search(title):
        return authors, title, None
    return [], "", None

def _parse_manual_author_title_reference(raw: str) -> dict[str, Any] | None:
    text = _strip_latex_markup(raw)
    # An electronic identifier can follow the publication details on another line.
    body = re.split(r"\s*[.,;]\s*(?=https?://|doi\s*:|arxiv\s*:)", text, maxsplit=1, flags=re.I)[0]
    publication = _MANUAL_JOURNAL_END.search(body)
    if publication:
        prefix = body[:publication.start()].rstrip(" ,;:")
        authors, title, journal = _manual_journal_span(prefix)
        pages = publication["pages"] or publication["early_pages"]
        if authors and (journal or (title and pages and not BOLD_VOLUME_RE.search(raw))):
            return {
                "entry_type": "article",
                "authors": authors,
                "title": title or None,
                "journal": journal,
                "volume": publication["volume"],
                "number": publication["labelled_issue"] or publication["issue"] or publication["early_issue"],
                "year": int(publication["year"] or publication["late_year"] or publication["terminal_year"]),
                "pages": pages,
            }

    # An issue can be printed without a volume, especially for year-based journals.
    issue_only = re.search(
        rf"\s+\((?P<year>{_MANUAL_YEAR})\)\s*,\s*(?:no\.?|issue)\s*(?P<number>\d+)"
        rf"\s*[,;:]\s*(?:pp?\.?\s*)?(?P<pages>{_MANUAL_PAGES})[.\s]*$", body, re.I,
    )
    if issue_only:
        authors, title, journal = _manual_journal_span(body[:issue_only.start()])
        if authors and journal:
            return {
                "entry_type": "article", "authors": authors, "title": title or None,
                "journal": journal, "year": int(issue_only["year"]),
                "number": issue_only["number"], "pages": issue_only["pages"],
            }

    # Delimited titles can be followed by an imprint, edition or series and a closing year.
    for boundary in re.finditer(r",\s*", body):
        book = _book_imprint_fields(body[boundary.end():])
        if not book:
            continue
        authors, title = _manual_author_prefix(body[:boundary.start()])
        if authors and title:
            series = re.search(r",\s*((?:[\w.-]+\s+){0,9}(?:studies|series)\s+\d+)$", title, re.I)
            if series:
                title = title[:series.start()].rstrip(" ,")
                book["series"] = series[1]
            return {"authors": authors, "title": title, **book}

    # An unmarked book title can also precede a complete imprint/place/year tuple.
    for boundary in re.finditer(r"(?<=\s)\((?=[^,()]+,)", body):
        book = _parenthesized_book_publication(body[boundary.start():])
        if not book:
            continue
        authors, title = _manual_author_prefix(body[:boundary.start()])
        if authors and title:
            series = re.search(rf",\s*((?:fascicule|fasc\.|series)\s+{_MANUAL_VOLUME})\s*$", title, re.I)
            if series:
                title = title[:series.start()].rstrip(" ,")
                book["series"] = series[1]
            if title:
                return {"authors": authors, "title": title, **book}

    # A named book series and a closing year supply a different publication boundary.
    year = re.search(rf",\s*\(?(?P<year>{_MANUAL_YEAR})\)?[.\s]*$", body)
    if year:
        prefix, separator, series = body[:year.start()].rpartition(",")
        if separator and _MANUAL_BOOK_SERIES.match(series.strip()):
            authors, title = _manual_author_prefix(prefix)
            if authors and title:
                return {
                    "entry_type": "book", "authors": authors, "title": title,
                    "series": series.strip(), "year": int(year["year"]),
                }

    # An explicit arXiv link supplies the preprint boundary. Its upload date stays
    # separate from the publication year, which may be absent in the citation.
    link = URL_RE.search(text)
    if link and not text[link.end():].strip(" .;,") and ARXIV_URL_RE.fullmatch(link[0].rstrip(".,;")):
        authors, title = _manual_author_prefix(body)
        if body != text and authors and title and not _MANUAL_FIELD_SEPARATOR.search(title):
            return {"authors": authors, "title": title}
    return None

_AUTHOR_YEAR_PREFIX = re.compile(
    rf"^(?P<names>[^()]+?)\s*(?:\((?P<year>{_MANUAL_YEAR})[a-z]?\)"
    rf"|,\s*(?P<comma_year>{_MANUAL_YEAR})[a-z]?\.)\s*"
)

_AUTHOR_YEAR_LOCATOR = re.compile(
    rf"\s+(?P<volume>{_MANUAL_VOLUME})(?:\s*\((?P<issue>[A-Za-z]?\d+)\))?\s*:\s*"
    rf"(?P<pages>{_PAGE_RANGE}|\d{{1,3}}(?:,\d{{3}})+|[A-Za-z]?\d+)[.\s]*$"
)

_CITATION_SENTENCE = re.compile(r"[.!?]\s+")

_CLEAR_SENTENCE = re.compile(r"(?<!\b[A-Z])\.\s+(?=[A-Z])|[!?]\s+(?=[A-Z])")

_AUTHOR_YEAR_REPORT = re.compile(r"(?:technical report|tech\.?\s*rep\.?)[,:\s]+(?P<institution>.+)", re.I)

_AUTHOR_YEAR_CREDIT = re.compile(r".+\((?:broadcaster|distributor|repository)\)\.?", re.I)

def _author_year_names(raw_names: str) -> dict[str, Any]:
    # A whole braced group can name an institution and may include the word "and".
    raw_names = raw_names.strip(" ,")
    group = _read_group(raw_names, 0)
    if group and group[1] == len(raw_names):
        name = _strip_latex_markup(group[0])
        if name and any(char.isalpha() for char in name):
            return {"authors": [name], "author_text": "{" + name + "}"}

    names = _strip_latex_markup(raw_names)
    more_authors = re.search(r"(?:,?\s+)et\s+al\.?$", names, re.I)
    if more_authors:
        names = names[:more_authors.start()]
    if not looks_like_author_list(names):
        return {}
    authors = _split_author_names(names)
    # Abbreviations without dots such as "Belloche S" are common in this style.
    if len(authors) == 1 and not (
        _MANUAL_INITIAL.search(names) or re.search(r"\b[A-Z]{1,4}$", names)
    ):
        return {}
    if more_authors:
        authors.append("others")
    return {"authors": authors}

def _author_year_publication(text: str) -> dict[str, Any]:
    # With the year already read from the prefix, a colon identifies the locator.
    if locator := _AUTHOR_YEAR_LOCATOR.search(text):
        journal = text[:locator.start()].strip(" ,;:")
        # Permit a comma within a journal name and periods in abbreviated words.
        if (journal and journal[0].isupper() and len(journal) <= 130
                and not re.search(r"[!?;]|\b[^\W\d_]{6,}\.\s", journal)
                and not URL_RE.search(journal)):
            return {
                "entry_type": "article", "journal": journal, "volume": locator["volume"],
                "number": locator["issue"], "pages": locator["pages"],
            }
    if report := _AUTHOR_YEAR_REPORT.fullmatch(text):
        return {"entry_type": "techreport", "institution": report["institution"].rstrip(". ")}
    if _AUTHOR_YEAR_CREDIT.fullmatch(text) or _AUTHOR_YEAR_INSTITUTION.match(text):
        return {"note": text}
    for pattern, publisher in _PUBLISHERS.items():
        if re.fullmatch(pattern, text.rstrip(". "), re.I):
            return {"entry_type": "book", "publisher": publisher}
    return {}

def _parse_author_year_reference(raw: str) -> dict[str, Any] | None:
    # A bibitem provides the whole record. In author-year styles the body still
    # needs a title boundary and may end in a journal, report, book or data credit.
    match = _AUTHOR_YEAR_PREFIX.match(raw.strip())
    if not match:
        return None

    fields = _author_year_names(match["names"])
    if not fields:
        return None
    fields["year"] = int(match["year"] or match["comma_year"])

    raw_body = match.string[match.end():].lstrip(" .,:;")
    group_start = re.match(r"(?:\\(?:emph|textit)\s*)?(?=\{)", raw_body)
    if group_start and (group := _read_group(raw_body, group_start.end())):
        suffix = raw_body[group[1]:].strip()
        if not suffix or suffix.startswith((".", ";")):
            title = _author_year_title(_strip_latex_markup(group[0]))
            trailing = _strip_latex_markup(suffix.lstrip(" .;"))
            publication = _author_year_publication(trailing) or ({"note": trailing} if trailing else {})
            if title:
                return {**fields, "title": title, **publication}

    body = _strip_latex_markup(raw_body)
    body = re.split(r"\s+(?=(?:URL\s+)?https?://|doi\s*:|arxiv\s*:)", body, maxsplit=1, flags=re.I)[0]
    for boundary in _CITATION_SENTENCE.finditer(body):
        publication = _author_year_publication(body[boundary.end():].strip())
        if publication:
            title = _author_year_title(body[:boundary.start() + 1])
            if title:
                return {**fields, "title": title, **publication}

    # Keep a title-only body when there is no unresolved publication boundary.
    if body and not (_AUTHOR_YEAR_LOCATOR.search(body) or _CLEAR_SENTENCE.search(body)):
        fields["title"] = _author_year_title(body) or None
    return fields

# A bold date immediately after the marked venue can be followed by volume and pages.
_YEAR_FIRST_LOCATOR = re.compile(
    rf"\s*[,;]\s*\**(?P<volume>{_MANUAL_VOLUME})\**(?:\s*\((?P<number>\d+)\))?"
    rf"\s*[,;:]\s*(?P<pages>{_MANUAL_PAGES})[.\s]*$"
)

def _parse_year_first_reference(raw: str) -> dict[str, Any] | None:
    # Locate the journal and numeric fields before reading the author/title prefix.
    for venue in VENUE_RE.finditer(raw):
        tail = raw[venue.end():].lstrip()
        year = BOLD_VOLUME_RE.match(tail)
        if not year:
            continue
        value = year["volume"] or year["legacy_volume"]
        if not re.fullmatch(_MANUAL_YEAR, value):
            continue
        locator = _YEAR_FIRST_LOCATOR.fullmatch(_strip_latex_markup(tail[year.end():]))
        if locator:
            authors, title = _inverted_author_prefix(_strip_latex_markup(raw[:venue.start()]))
            if authors and title:
                return {
                    "authors": authors, "title": _author_year_title(title), "year": int(value),
                    "journal": _strip_latex_markup(venue[1] or venue[2]).strip(" *"),
                    "entry_type": "article",
                    **{key: item for key, item in locator.groupdict().items() if item},
                }

    # Semicolon-separated names can also precede a plain book title and imprint.
    if ";" in raw:
        authors, title_and_imprint = _inverted_author_prefix(_strip_latex_markup(raw))
        if authors and (book := re.fullmatch(rf"(.+),\s*([^,]+),\s*({_MANUAL_YEAR})[.\s]*", title_and_imprint)):
            if _extract_publisher(book[2], "book"):
                return {"authors": authors, "title": _author_year_title(book[1]), "publisher": book[2],
                        "year": int(book[3]), "entry_type": "book"}
    return None

def _parse_quoted_reference(raw: str) -> dict[str, Any] | None:
    for match in QUOTED_TITLE_RE.finditer(raw):
        prefix = raw[:match.start()]
        # A quotation elsewhere in the citation may be an annotation or part of a venue name.
        if not prefix.strip(" ,.;:") or _author_prefix(_strip_latex_markup(prefix)):
            return _parse_separated_reference(prefix, _quoted_title(match), raw[match.end():])
    return None

# [THÊM] Đọc văn bản trong vùng References, kể cả khi tác giả không dùng \bibitem.
_PROSE_AUTHOR_YEAR = re.compile(
    rf"^(?P<authors>[^()]+?)\s*(?:\((?P<paren>{_MANUAL_YEAR})[a-z]?"
    rf"(?:,\s*{_BLOCK_MONTH}(?:\s+\d{{1,2}})?)?\)\s*[.,:]?"
    rf"|(?:,\s*|\s+|~)(?P<plain>{_MANUAL_YEAR})[a-z]?\.)\s*", re.S | re.I,
)

_PROSE_LOCATOR = re.compile(
    rf"(?P<volume>\d{{1,5}})(?:\s*\((?P<number>[A-Za-z0-9][\w .\u2013-]*)\)|"
    rf"\.(?P<dotted>[A-Za-z]?\d+))?"
    rf"(?:\s*[,:\s]\s*(?:pp?\.?\s*|Article\s+)?(?P<pages>(?:{_MANUAL_PAGES}|[A-Za-z]+\d+)(?:\.e\d+)?))?[.\s]*$",
    re.I,
)

_PROSE_CREDIT = re.compile(r"^.*?\b(?:report|working paper|technical paper)\b.*$", re.I)

_PROSE_BYLINE_END = re.compile(r"(?<!\b[A-Z])\.\s+(?=[A-Z\\])|[!?]\s+(?=[A-Z])")

_PROSE_REPOSITORY = re.compile(r"(?:Zenodo|figshare|OSF|HAL|Dataverse)", re.I)

_PROSE_ABBREVIATED_JOURNAL = re.compile(r"(?:[A-Z][a-z]{1,10}\.\s*){1,5}(?:[A-Z][a-z]*\.?)?")

_PROSE_UNMARKED_CONTAINER = re.compile(r"^In:\s+|^In\s+", re.I)

_PROSE_CONTAINER_VOLUME = re.compile(r",\s*volume\s+(\d+)\b", re.I)

_PROSE_LEGACY_PREPRINT = re.compile(r"\barXiv\s+preprint\s+([a-z][a-z.-]*/\d{7})(?:v\d+)?\b", re.I)

def _prose_publication(raw: str) -> dict[str, Any]:
    # Read publication metadata from a venue span and its tail, independent of title.
    raw = raw.strip(" \r\n\t,.;:")
    if container := _block_container(raw):
        return container
    italic = _leading_italic_span(raw)
    if italic:
        venue, end = italic
        tail = _strip_latex_markup(raw[end:]).strip(" ,.;:")
        if inline_volume := re.fullmatch(r"(.+),\s*(\d{1,5})", venue):
            venue = inline_volume[1]
            tail = inline_volume[2] + tail if tail.startswith("(") else f"{inline_volume[2]}, {tail}".rstrip(" ,")
        if re.match(r"^arxiv\b", venue, re.I):
            return {"entry_type": "article"}
        fields = _parse_separated_reference("", None, raw)
        fields.pop("title", None)
        fields.pop("authors", None)
        fields.pop("author_text", None)
        tail = _PROSE_INDICATOR.split(tail, maxsplit=1)[0].strip(" ,.;:")
        # Accept year before a page range and issue labels such as "no. 49".
        tail = re.sub(rf"\s*\(({_MANUAL_YEAR})\)\s*:?", " ", tail).strip()
        tail = re.sub(r",\s*(?:no\.?|issue)\s*(\d+)", r"(\1)", tail, flags=re.I)
        if locator := _PROSE_LOCATOR.fullmatch(tail):
            fields.update({key: locator[key] for key in ("volume", "pages") if locator[key]})
            if number := locator["number"] or locator["dotted"]:
                fields["number"] = number
        if "booktitle" not in fields:
            fields.update(journal=venue, entry_type="article")
        return {key: value for key, value in fields.items() if value}

    text = _PROSE_INDICATOR.split(_strip_latex_markup(raw), maxsplit=1)[0].strip(" ,.;:")
    if not text:
        return {}
    if _PROSE_REPOSITORY.fullmatch(text):
        return {"note": text}
    if report := _PROSE_CREDIT.fullmatch(text):
        return {"entry_type": "techreport", "note": report[0]}
    if publisher := _extract_publisher(text, "book"):
        if lead := _PROSE_UNMARKED_CONTAINER.match(text):
            volume = _PROSE_CONTAINER_VOLUME.search(text)
            pages = _PAGE_LABEL.search(text)
            stop = min((anchor.start() for anchor in (volume, pages) if anchor), default=0)
            if stop > lead.end():
                result = {
                    "entry_type": "incollection", "booktitle": text[lead.end():stop].rstrip(" ,"),
                    "publisher": publisher,
                }
                if volume:
                    result["volume"] = volume[1]
                if pages:
                    result["pages"] = pages[1]
                return result
        return {"entry_type": "book", "publisher": publisher, "address": _extract_address(text)}
    if _BLOCK_INSTITUTIONAL_AUTHOR.search(text):
        return {"entry_type": "techreport", "institution": text}
    for separator in re.finditer(r"[,.\s]+\s*(?=\d{1,5}(?:[ .(:,]|$))", text):
        venue = text[:separator.start()].strip(" ,;:")
        if not venue or len(venue) > 130 or re.search(r"[!?;]", venue):
            continue
        if _CLEAR_SENTENCE.search(venue) and not _PROSE_ABBREVIATED_JOURNAL.fullmatch(venue):
            continue
        if locator := _PROSE_LOCATOR.fullmatch(text[separator.end():]):
            fields = {"entry_type": "article", "journal": venue, "volume": locator["volume"]}
            if number := locator["number"] or locator["dotted"]:
                fields["number"] = number
            if pages := locator["pages"]:
                fields["pages"] = pages
            return fields
    if "." in text and _PROSE_ABBREVIATED_JOURNAL.fullmatch(text):
        return {"entry_type": "article", "journal": text}
    if re.fullmatch(r"(?:[A-Z][\w/&-]*\s+){0,5}(?:Reports|Review|Journal|Letters)", text):
        return {"entry_type": "article", "journal": text}

    return {}

def parse_manual_text(raw: str) -> dict[str, Any] | None:
    """Parse prose only when a bibliography supplies entry boundaries."""
    raw = raw.strip()
    # Online sources can have an explicit access date and no publication year.
    if re.search(r"\b(?:accessed|retrieved)\b", raw, re.I) and URL_RE.search(_strip_latex_markup(raw)):
        if quote := QUOTED_TITLE_RE.search(raw):
            author = _strip_latex_markup(raw[:quote.start()]).strip(" .,;:")
            if author and len(author.split()) <= 8 and re.search(r"\b(?:accessed|retrieved)\b", raw[quote.end():], re.I):
                note = re.split(r"(?i)\bURL\b|https?://", _strip_latex_markup(raw[quote.end():]), maxsplit=1)[0]
                return {"title": _quoted_title(quote), "authors": [author], "entry_type": "misc",
                        "author_text": "{" + author + "}", "note": note.strip(" .,:;")}
    if date := _PROSE_AUTHOR_YEAR.match(raw):
        online = bool(re.search(r"\bavailable\s+at\s*:", raw, re.I))
        if fields := _prose_authors(date["authors"], online=online):
            fields["year"] = int(date["paren"] or date["plain"])
            body = raw[date.end():].strip()
            if title := QUOTED_TITLE_RE.match(body):
                return {**_prose_publication(body[title.end():]), **fields, "title": _quoted_title(title)}
            if styled_title := _leading_italic_span(body):
                title, end = styled_title
                return {**_prose_publication(body[end:]), **fields, "title": _author_year_title(title)}
            if venue := _PROSE_VENUE.search(body):
                title = body[:venue.start()]
                container_start = re.search(r"[,.\s]+(?P<start>\bin:?)\s*$", title, flags=re.I)
                if container_start:
                    tail = re.sub(r"^in:", "In", body[container_start.start("start"):], flags=re.I)
                    publication = _prose_publication(tail)
                    title = title[:container_start.start()]
                else:
                    publication = _prose_publication(body[venue.start():])
                if title.strip() and publication:
                    return {**publication, **fields, "title": _author_year_title(_strip_latex_markup(title))}
            for sentence in _CITATION_SENTENCE.finditer(body):
                if publication := _prose_publication(body[sentence.end():]):
                    title = _author_year_title(_strip_latex_markup(body[:sentence.end()]))
                    if title:
                        return {**publication, **fields, "title": title}
            for imprint in re.finditer(r",\s+(?=[A-Z])", body):
                tail = body[imprint.end():]
                if ":" in tail and (publication := _prose_publication(tail)).get("publisher"):
                    title = _author_year_title(_strip_latex_markup(body[:imprint.start()]))
                    return {**publication, **fields, "title": title}
            body = _PROSE_INDICATOR.split(body, maxsplit=1)[0].strip()
            if online or not _CLEAR_SENTENCE.search(_strip_latex_markup(body)):
                fields["title"] = _author_year_title(_strip_latex_markup(body))
            return fields if fields.get("title") else None

    if title := QUOTED_TITLE_RE.search(raw):
        if authors := _prose_authors(raw[:title.start()]):
            suffix = raw[title.end():]
            fields = _prose_publication(suffix)
            if not fields.get("year") and (year := YEAR_RE.search(_PROSE_INDICATOR.split(suffix, maxsplit=1)[0])):
                fields["year"] = int(year[0])
            # A preprint may place its year after the stable identifier.
            if not fields.get("year") and (year := re.search(rf"[,(\s]({_MANUAL_YEAR})\)?[.\s]*$", suffix)):
                fields["year"] = int(year[1])
            if fields.get("year") or EXPLICIT_ARXIV_RE.search(suffix) or DOI_RE.search(suffix):
                return {**fields, **authors, "title": _quoted_title(title)}

    for boundary in _PROSE_BYLINE_END.finditer(raw):
        authors = _prose_authors(raw[:boundary.start()])
        if not authors:
            continue
        rest = raw[boundary.end():].strip()
        if styled_title := _leading_italic_span(rest):
            title, end = styled_title
            if year := re.search(rf"(?<!\d)({_MANUAL_YEAR})[.\s]*$", rest[end:]):
                return {**authors, "title": _author_year_title(title), "year": int(year[1])}
        if identifier := EXPLICIT_ARXIV_RE.search(rest) or _PROSE_LEGACY_PREPRINT.search(rest):
            # Only text before the explicit identifier is a candidate title.
            title = _author_year_title(_strip_latex_markup(rest[:identifier.start()]))
            if title and (year := re.search(rf"[,(\s]\s*({_MANUAL_YEAR})\)?[.\s]*$", rest[identifier.end():])):
                return {**authors, "title": title, "year": int(year[1]), "arxiv_id": identifier[1], "entry_type": "article"}
        if venue := _PROSE_VENUE.search(rest):
            if fields := _prose_publication(rest[venue.start():]):
                title = _author_year_title(_strip_latex_markup(rest[:venue.start()]))
                if title and (year := YEAR_RE.search(_PROSE_INDICATOR.split(rest[venue.end():], maxsplit=1)[0])):
                    return {**fields, **authors, "title": title, "year": int(year[0])}
    return None
