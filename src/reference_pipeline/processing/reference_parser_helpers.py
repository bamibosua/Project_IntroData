"""Shared regex patterns and text/field helpers for bibitem parsing."""
from __future__ import annotations

import re
from typing import Any
from unicodedata import normalize


YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")

DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+\b", re.IGNORECASE)

ARXIV_RE = re.compile(r"\b(?:arXiv\s*:\s*)?(\d{4}\.\d{4,5})(?:v\d+)?\b", re.IGNORECASE)

# [THÊM] Dùng chung định dạng ID cho eprint và URL arXiv, gồm cả ID kiểu cũ.
ARXIV_ID_PATTERN = r"(?:\d{4}\.\d{4,5}|[a-z][a-z.-]*/\d{7})(?:v\d+)?"

ARXIV_ID_RE = re.compile(ARXIV_ID_PATTERN, re.IGNORECASE)

EXPLICIT_ARXIV_RE = re.compile(rf"\barXiv\s*:\s*({ARXIV_ID_PATTERN})\b", re.IGNORECASE)

# Search across line breaks in hand-written bibitems and BibTeX-generated .bbl.
# A TeX accent such as \"o is not a plain quote delimiter.
QUOTED_TITLE_RE = re.compile(
    r"\x60\x60(?P<latex>.+?)(?:''|(?<!\\)[\"\u201d](?=\s*(?:[,.;:]|in\b|\\(?:emph|textit)\b|$)))"
    r"|\u201c(?P<curly>.+?)\u201d"
    r'|(?<!\\)"(?P<plain>.+?)(?<!\\)"',
    re.DOTALL,
)

BOLD_VOLUME_RE = re.compile(
    r"\\textbf\s*\{\s*\**(?P<volume>\d+)\**(?:\s*\((?P<number>\d+)\))?\s*\}"
    r"|\{\s*\\bf(?:series)?\s+(?P<legacy_volume>\d+)(?:\s*\((?P<legacy_number>\d+)\))?\s*\}"
)

ARXIV_URL_RE = re.compile(
    r"https?://(?:www\.|export\.)?arxiv\.org/(?:abs|pdf|html)/"
    rf"({ARXIV_ID_PATTERN})"
    r"(?:\.pdf)?(?:[?#][^\s]*)?",
    re.IGNORECASE,
)

URL_RE = re.compile(r"https?://[^\s<>{}\]]+", re.IGNORECASE)

# \emph{X}, \textit{X}, {\em X}, {\it X}
VENUE_RE = re.compile(
    r"\\(?:emph|textit)\s*\{([^{}]+)\}|\{\s*\\(?:em|it|sl)\s+([^{}]+)\}"
)

_PUBLISHERS = {
    r"american institute of physics": "American Institute of Physics",
    r"american mathematical society": "American Mathematical Society",
    r"aip publishing": "AIP Publishing",
    r"aip press": "AIP Press",
    r"american physical society": "American Physical Society",
    r"iop publishing": "IOP Publishing",
    r"institute of physics": "Institute of Physics",
    r"ieee": "IEEE",
    r"acm": "ACM",
    r"springer(?:[- ]verlag)?": "Springer",
    r"routledge": "Routledge",
    r"(?:walter\s+)?de\s+gruyter(?:\s+gmbh)?": "De Gruyter",
    r"birkh[a\u00e4]user": "Birkh\u00e4user",
    r"elsevier": "Elsevier",
    r"wiley(?:[- ]vch)?": "Wiley",
    r"taylor\s*(?:&|and)\s*francis": "Taylor & Francis",
    r"cambridge university press": "Cambridge University Press",
    r"oxford university press": "Oxford University Press",
    r"(?:oxford at the )?clarendon press": "Clarendon Press",
    r"princeton university press": "Princeton University Press",
    r"world scientific(?: publishing company)?": "World Scientific Publishing Company",
    r"mit press": "MIT Press",
    r"nature publishing group": "Nature Publishing Group",
    r"academic press": "Academic Press",
    r"plenum(?: press)?": "Plenum",
    r"kluwer(?: academic publishers)?": "Kluwer Academic Publishers",
    r"(?:the )?macmillan(?: press(?: limited)?)?": "Macmillan Press",
    r"crc press": "CRC Press",
    r"siam": "SIAM",
    r"optica publishing group": "Optica Publishing Group",
    r"optical society of america": "Optical Society of America",
}

def _extract_address(text: str) -> str | None:
    """Trích thành phố xuất bản từ bibitem kiểu plain."""
    m = re.search(
        r"\b(New York|Cambridge|London|Berlin|Heidelberg|Boston|Amsterdam|"
        r"Boca Raton|Upper Saddle River|Hoboken|Oxford|Paris|Tokyo|"
        r"San Francisco|Washington|Vienna|Singapore|Seoul)\b",
        text, re.I
    )
    return m.group(0).title() if m else None

_EDITION_ORDINALS = {
    "first": "1", "second": "2", "third": "3", "fourth": "4", "fifth": "5",
    "sixth": "6", "seventh": "7", "eighth": "8", "ninth": "9", "tenth": "10",
}

_SPELLED_EDITION = re.compile(
    rf"\b({'|'.join(_EDITION_ORDINALS)})\s+ed(?:ition)?\b", re.I,
)

def _extract_edition(text: str) -> str | None:
    """Trích số edition từ bibitem kiểu plain. Trả về chuỗi số (vd '7', '2')."""
    m = re.search(r"\b(\d+)(?:st|nd|rd|th)\s+ed(?:ition)?\.?", text, re.I)
    if m:
        return m.group(1)
    m = re.search(r"\bedition\s+(\d+)\b", text, re.I)
    if m:
        return m.group(1)
    # "7th edition" / "edition 7" đã bắt; thêm "ed. 7" / "7 ed."
    m = re.search(r"\bed\.\s+(\d+)\b", text, re.I)
    if m:
        return m[1]
    # Editions may be written out in the source, for example "second edition".
    ordinal = _SPELLED_EDITION.search(text)
    return _EDITION_ORDINALS[ordinal[1].casefold()] if ordinal else None

def _extract_publisher(text: str, entry_type: str | None = None) -> str | None:
    # 1. "published by X": nguồn ghi rõ nên luôn tin
    m = re.search(r"published by\s+([^.,;()]+)", text, re.I)
    if m:
        return m.group(1).strip()
    # 2. Đoán từ danh sách nhà xuất bản: chỉ áp dụng cho sách/báo cáo/manual
    #    để tránh nhầm "IEEE Transactions..." thành publisher của bài báo
    if entry_type in {"book", "techreport", "manual"}:
        for pattern, canonical in _PUBLISHERS.items():
            if re.search(rf"\b{pattern}\b", text, re.I):
                return canonical
    return None

# ---------------------------------------------------------------------------
# Helpers đọc nhóm {...} cân bằng ngoặc (cho REVTeX / APS)
# ---------------------------------------------------------------------------
def _read_group(s: str, i: int):
    """Đọc nhóm {...} cân bằng ngoặc bắt đầu từ vị trí i (bỏ qua khoảng trắng).
    Trả về (nội dung, vị trí sau dấu }) hoặc None."""
    n = len(s)
    while i < n and s[i].isspace():
        i += 1
    if i >= n or s[i] != "{":
        return None
    depth, j, start = 0, i, i + 1
    while j < n:
        c = s[j]
        if c == "\\":
            j += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return s[start:j], j + 1
        j += 1
    return None

def _find_cmd_args(s: str, cmd: str) -> list[str]:
    """Trả về đối số {…} đầu tiên của mọi lần xuất hiện \\cmd{…}."""
    out = []
    for m in re.finditer(rf"\\{cmd}\s*(?=\{{)", s):
        g = _read_group(s, m.end())
        if g:
            out.append(g[0])
    return out

def _parse_bibinfo(raw: str) -> dict[str, list[str]]:
    """\\bibinfo {name} {value} -> {name: [value, ...]}."""
    fields: dict[str, list[str]] = {}
    for m in re.finditer(r"\\bibinfo\s*(?=\{)", raw):
        g1 = _read_group(raw, m.end())
        if not g1:
            continue
        name, pos = g1
        g2 = _read_group(raw, pos)
        if g2:
            # [SỬA] Nhận archivePrefix và primaryClass như các tên trường viết thường.
            fields.setdefault(name.strip().lower(), []).append(g2[0])
    return fields

_TEX_ACCENTS = {
    "'": "\u0301", "\x60": "\u0300", '"': "\u0308", "^": "\u0302",
    "~": "\u0303", "=": "\u0304", ".": "\u0307", "c": "\u0327", "v": "\u030c",
}

_TEX_ACCENT = re.compile(
    r"""(?<!\\)\\(['\x60"^~=\.]|[cv](?=\s|\{))\s*(?:\{(\\[ij]|[A-Za-z])\}|(\\[ij](?![A-Za-z])|[A-Za-z]))"""
)

_INLINE_MATH = re.compile(r"((?<!\\)\$(?:\\.|[^$\\\n])+\$)")

_TEX_LETTERS = {
    "aa": "\u00e5", "AA": "\u00c5", "ae": "\u00e6", "AE": "\u00c6",
    "oe": "\u0153", "OE": "\u0152", "o": "\u00f8", "O": "\u00d8",
    "l": "\u0142", "L": "\u0141", "ss": "\u00df",
}

_TEX_LETTER = re.compile(r"\\(aa|AA|ae|AE|oe|OE|ss|o|O|l|L)(?![A-Za-z])(?:\{\}|[ \t]+)?")

def _strip_latex_markup(text: str) -> str:
    # Keep inline formulas, including their commands, in citation text.
    parts = _INLINE_MATH.split(text) if "$" in text else [text]
    parts[::2] = map(_strip_latex_text, parts[::2])
    return "".join(parts).strip()

def _strip_latex_text(text: str) -> str:
    # Decode TeX accents and letter commands before checking author names.
    text = _TEX_ACCENT.sub(
        lambda m: normalize("NFC", (m[2] or m[3]).lstrip("\\") + _TEX_ACCENTS[m[1]]),
        text,
    )
    # Discard BibTeX spacing penalties and natbib's year-disambiguation letter.
    text = re.sub(r"\\penalty\s*[+-]?\d+\s*", "", text)
    text = re.sub(r"\\natexlab\s*\{[a-z]\}", "", text, flags=re.I)
    text = _TEX_LETTER.sub(lambda match: _TEX_LETTERS[match[1]], text)
    text = re.sub(r"\\([&%#])", r"\1", text)
    text = re.sub(r"(?<=[^\W\d_])\\:(?=[a-z])", "", text)
    text = re.sub(r"\\\\(?:\[[^\]\n]*\])?|\\(?:[ \t]+|[,;:<>])", " ", text)
    text = re.sub(r"\s+([.,;:])", r"\1", text)
    text = re.sub(r"\\textquotesingle\b\s*(?:\{\})?", "'", text)
    text = text.replace(r"\-", "")
    text = re.sub(r"\\newblock\b", " ", text)
    text = re.sub(r"\{\s*\\(?:em|it|sl)\s+([^{}]*)\}", r"\1", text)
    text = re.sub(r"\\(?:emph|textit|textbf|textrm|texttt)\s*\{([^{}]*)\}", r"\1", text)
    text = re.sub(r"\\url\s*\{([^{}]*)\}", r"\1", text)
    text = re.sub(r"\\href\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r"\2 (\1)", text)
    text = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?", " ", text)
    text = text.replace("{", "").replace("}", "")
    text = re.sub(r"~", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text

def _split_author_names(text: str) -> list[str]:
    # Some handwritten entries stick the conjunction directly after an initial.
    text = re.sub(r"(?<=\.)and\s+", " and ", text, flags=re.I)
    parts = re.split(r"[,;]\s*(?:(?:and|\\&|&)\s+)?|\s+(?:and|\\&|&)\s+", text, flags=re.I)
    names: list[str] = []
    for part in parts:
        part = part.strip(" ,;:")
        if not part:
            continue
        # Keep an inverted name such as "Brenner, M. P." in a single entry.
        if names and re.fullmatch(r"(?:[A-Z]\.\s*)+", part):
            names[-1] += f", {part}"
        else:
            names.append(part)
    return names

# In inverted author lists, a comma can also belong within an individual name.
_FAMILY_WORD = r"[^\W\d_]+(?:[-'\u2019][^\W\d_]+)*"

_FAMILY_NAME = rf"{_FAMILY_WORD}(?:\s+{_FAMILY_WORD}){{0,4}}"

_GIVEN_INITIAL = r"[A-Z][a-z]{0,2}\."

_GIVEN_INITIALS = rf"{_GIVEN_INITIAL}(?:\s*-?\s*{_GIVEN_INITIAL})*"

_INVERTED_NAME = re.compile(rf"(?P<family>{_FAMILY_NAME}),\s*(?P<initials>{_GIVEN_INITIALS})(?!\w)")

_NAME_MISSING_COMMA = re.compile(rf"(?P<family>{_FAMILY_NAME})\s+(?P<initials>{_GIVEN_INITIALS})(?!\w)")

_AUTHOR_SEPARATOR = re.compile(r"\s*(?:(?P<semicolon>;)|,)\s*(?:(?:and|&)\s+)?|\s+(?:and|&)\s+", re.I)

_MORE_AUTHORS = re.compile(r"^[\s,;]*et\s+al\.?(?:$|(?=\s))", re.I)

def _inverted_author_prefix(text: str) -> tuple[list[str], str]:
    pos = 0
    authors = []
    allow_missing_comma = False
    while True:
        name = _INVERTED_NAME.match(text, pos)
        if not name and allow_missing_comma:
            name = _NAME_MISSING_COMMA.match(text, pos)
        if not name:
            break
        authors.append(f"{name['family']}, {name['initials']}")
        pos = name.end()
        if more := _MORE_AUTHORS.match(text[pos:]):
            authors.append("others")
            pos += more.end()
            break
        separator = _AUTHOR_SEPARATOR.match(text, pos)
        if not separator:
            break
        allow_missing_comma = bool(separator["semicolon"])
        pos = separator.end()
    return authors, text[pos:].strip()

def looks_like_author_list(text: str) -> bool:
    """Recognize names conservatively when a citation has no explicit title delimiter."""
    text = re.sub(r"^(?:and\s+|\\?&\s+)", "", text, flags=re.I)
    text = re.sub(r"(?:,?\s+)et\s+al\.?$", "", text, flags=re.I)
    names = _split_author_names(text)
    particles = {"da", "de", "del", "di", "du", "la", "le", "van", "von", "den", "der", "y"}
    for name in names:
        words = re.findall(r"[^\W\d_]+(?:[-'\u2019][^\W\d_]+)*", name)
        if not 2 <= len(words) <= 8 or any(not ch.isalpha() and ch not in " .,-'\u2019" for ch in name):
            return False
        if words[0].casefold() in {"a", "an", "as", "for", "in", "of", "on", "the", "towards"} and not re.match(r"^[A-Z]\.", name):
            return False
        if any(not word[0].isupper() and word.casefold() not in particles for word in words):
            return False
    return bool(names)

def _unquoted_author_title(prefix: str) -> tuple[str, str | None]:
    # First recognize author/year/title, then an author list followed by a comma and title.
    marker = re.search(r"\(((?:19|20)\d{2})\)\.?\s*", prefix)
    if marker and looks_like_author_list(prefix[:marker.start()].strip(" ,.;:")):
        title = prefix[marker.end():].strip(" ,.;:") or None
        return prefix[:marker.end()], title
    text = prefix.strip(" ,;:")
    if looks_like_author_list(text):
        return text, None
    candidates = re.finditer(r",\s+|(?<!\b[A-Z])\.\s+", text)
    for boundary in reversed(list(candidates)):
        authors = text[:boundary.start()].strip(" ,;:")
        title = text[boundary.end():].strip(" ,.;:")
        if (len(title.split()) >= 2 and looks_like_author_list(authors)
                and not looks_like_author_list(title)):
            return authors, title
    return "", None

_PAGE_RANGE = r"[A-Za-z]?\d+\s*[-\u2013\u2014]+\s*[A-Za-z]?\d+"

_PLAIN_JOURNAL_TAIL = re.compile(
    r"^(?P<journal>[A-Z][^\d,;()]{1,100}?)\s*(?:[,;]\s*)?(?:[Vv](?:ol(?:ume)?)?\.?\s+|\s+)(?P<volume>\d{1,5})"
    r"(?:\s*\((?P<number>\d{1,4})\)(?=\s*\())?"
    rf"(?:\s*\((?P<early_year>(?:19|20)\d{{2}})\)\s*[,;:]?\s*(?P<after>{_PAGE_RANGE}|\d+)?"
    rf"|\s*[,;:]\s*(?P<before>{_PAGE_RANGE}|\d+)\s*\((?P<late_year>(?:19|20)\d{{2}})\))"
    r"(?=$|[\s.,;)])"
)

def _plain_journal_fields(text: str) -> dict[str, Any]:
    # Journal, volume(issue), year and pages form one anchored publication tail.
    match = _PLAIN_JOURNAL_TAIL.match(text)
    if not match:
        return {}
    return {
        "journal": match["journal"].strip(" ,;:"),
        "volume": match["volume"],
        "number": match["number"],
        "year": int(match["early_year"] or match["late_year"]),
        "pages": match["after"] or match["before"],
    }

# Read the publication tail from the right. The same book/journal can have different
# punctuation, volume typography, issue labels and page or article-number suffixes.
_MANUAL_VOLUME = r"(?:\d{1,5}|[IVXLCDM]{1,10})"

_MANUAL_YEAR = r"(?:18|19|20)\d{2}"

_ARTICLE_NUMBER = r"(?:article|paper)\s+(?:number|no\.?)\s+"

_ALPHANUMERIC_ARTICLE = r"\d+[A-Za-z]\d+"

_MANUAL_PAGES = rf"(?:{_PAGE_RANGE}|(?:{_ALPHANUMERIC_ARTICLE}|[A-Za-z]?\d+)(?!\w|\.\d))"

_MANUAL_NUMERIC_SEPARATOR = r"(?:\s*[,;:]\s*|\s+)"

_MANUAL_JOURNAL_END = re.compile(
    rf"(?<=[\s,])(?P<volume>{_MANUAL_VOLUME})(?:\s*\((?P<issue>\d{{1,4}})\)(?=\s*\())?"
    rf"(?:\s*\((?P<year>{_MANUAL_YEAR})\)"
    rf"(?:\s*[,;]\s*(?:no\.?|issue)\s*(?P<labelled_issue>\d+))?"
    rf"(?:\s*[,;:]?\s*(?:{_ARTICLE_NUMBER}|pp?\.?\s*)?(?P<pages>{_MANUAL_PAGES}))?"
    rf"|{_MANUAL_NUMERIC_SEPARATOR}(?:(?P<early_issue>\d{{1,3}}){_MANUAL_NUMERIC_SEPARATOR}"
    rf"(?={_ALPHANUMERIC_ARTICLE}\b))?(?P<early_pages>{_MANUAL_PAGES})"
    rf"(?:\s*\((?P<late_year>{_MANUAL_YEAR})\)|\s*,\s*(?P<terminal_year>{_MANUAL_YEAR})))"
    r"(?:\s*,\s*\d+\s*pp\.)?[.\s]*$",
    re.IGNORECASE,
)

_MANUAL_FIELD_SEPARATOR = re.compile(r"[,;]\s*|(?<!\b[A-Z])\.\s+(?=[A-Z])")

_MANUAL_INITIAL = re.compile(r"\b[^\W\d_]\.", re.UNICODE)

_MANUAL_BOOK_SERIES = re.compile(
    r"^(?:[\w.-]+\s+){0,3}(?:lectures in|lecture notes in|monographs in|graduate texts in)\b",
    re.IGNORECASE,
)

_MANUAL_JOURNAL_WORD = re.compile(
    r"\b(?:journal|transactions|proceedings|letters|annals|annali|bulletin|reviews|"
    r"publicacions|publications|publica[c?][o?]es)\b",
    re.IGNORECASE,
)

_MANUAL_VENUE_ABBREVIATION = re.compile(r"(?:[\w-]+\s+){0,2}[A-Z][^\W\d_]{0,12}\.")

_MANUAL_FULL_NAME = re.compile(r"[A-Z][^\W\d_]+(?:[-'][^\W\d_]+)*(?:\s+[A-Z][^\W\d_]+(?:[-'][^\W\d_]+)*){1,2}")

def _manual_author_prefix(text: str, *, require_initials: bool = False) -> tuple[list[str], str]:
    # Initials or an explicit conjunction anchor a complete author span. Allow
    # full given names in the same list as abbreviated or inverted names.
    authors, remainder = [], ""
    for boundary in _MANUAL_FIELD_SEPARATOR.finditer(text):
        prefix = text[:boundary.start()]
        if not looks_like_author_list(prefix):
            continue
        names = _split_author_names(prefix)
        linked_last_name = re.search(r"\b(?:and\s+)[^,;]+$|\s&\s[^,;]+$", prefix, re.I)
        if require_initials and not (linked_last_name or all(_MANUAL_INITIAL.search(name) for name in names)):
            continue
        has_name_marker = any(_MANUAL_INITIAL.search(name) for name in names) or re.search(
            r"\band\b|\s&\s", prefix, re.IGNORECASE,
        )
        if has_name_marker and all(_MANUAL_INITIAL.search(name) or _MANUAL_FULL_NAME.fullmatch(name) for name in names):
            authors, remainder = names, text[boundary.end():].strip()
    return authors, remainder

_AUTHOR_YEAR_INSTITUTION = re.compile(
    r"(?:Institute|Department|Centre|Center|Agency|Ministry)\s+(?:for|of)\s+\S",
    re.I,
)

def _author_year_title(text: str) -> str:
    # Drop citation punctuation while preserving a terminal acronym or question mark.
    title = text.strip(" ,:;")
    if title.endswith(".") and not re.search(r"\b(?:[A-Z]\.){1,}$", title):
        title = title[:-1].rstrip()
    return title

def _clean_doi(value: str | None) -> str | None:
    if not value:
        return None
    value = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", value, flags=re.I)
    value = re.sub(r"^doi\s*:\s*", "", value, flags=re.I)
    return value.rstrip(".,; )]}")

def _extract_venue(raw: str) -> str | None:
    """Read the first italic venue, ignoring abbreviations in the author list."""
    for match in VENUE_RE.finditer(raw):
        venue = _strip_latex_markup(match[1] or match[2]).strip(" \t*,:;")
        if venue.casefold().rstrip(".") == "et al":
            continue
        if venue:
            return venue
    return None

def _quoted_title(match: re.Match[str]) -> str:
    title = next(value for value in match.groups() if value)
    return _strip_latex_markup(title).strip(" *.,:;")

def _extract_title(raw: str) -> str | None:
    quoted = QUOTED_TITLE_RE.search(raw)
    if quoted:
        return _quoted_title(quoted) or None

    # Plain BibTeX styles usually have separate author, title and venue blocks.
    blocks = [block.strip() for block in re.split(r"\\newblock\b", raw) if block.strip()]
    if len(blocks) >= 3:
        title = _strip_latex_markup(blocks[1]).strip(" .,:;")
        # A title can be italic. A second block that includes publication details is a venue.
        if (title and not re.match(r"^(?:in\s|doi\s*:|arXiv\s*:|https?://)", title, re.I)
                and not DOI_RE.search(title)
                and not re.search(r"\b(?:vol|no|pp)\.\s*\d+|\b\d+(?:\(\d+\))?\s*:\s*\d+", title, re.I)
                and not re.search(r"\b(?:19|20)\d{2}\)?$", title)):
            return title
    return None

_BLOCK_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"

_PAGE_LABEL = re.compile(rf"\b(?:pages|pp?\.?)\s+({_MANUAL_PAGES})", re.I)

_BLOCK_ORGANIZATION = re.compile(r"\b(?:incorporated|inc\.?|corporation|corp\.?|ltd\.?|limited)\b", re.I)

_BLOCK_INSTITUTIONAL_AUTHOR = re.compile(
    r"\b(?:parliament|council|legislature|university|association|committee|department|"
    r"commission|bureau|agency|institute|foundation|times|press)$",
    re.I,
)

def _leading_italic_span(text: str) -> tuple[str, int] | None:
    marker = re.match(r"\\(?:emph|textit)\s*(?=\{)", text)
    if marker:
        group = _read_group(text, marker.end())
    elif re.match(r"\{\s*\\(?:em|it|sl)\b", text):
        group = _read_group(text, 0)
    else:
        return None
    return (_strip_latex_markup(group[0]).strip(" *"), group[1]) if group else None

def _leading_italic_group(text: str) -> str | None:
    span = _leading_italic_span(text)
    return span[0] if span else None

def _author_prefix(text: str) -> str | None:
    # The selected format supplies the span. Validate it before writing author metadata.
    text = re.sub(r"\s*\(((?:19|20)\d{2})\)[.,;\s]*$", "", text)
    text = re.sub(r"\s+", " ", text).strip(" ,.;:([")
    return text if looks_like_author_list(text) else None

def _extract_vol_pages(text: str) -> dict[str, str]:
    """Trích volume / number / pages từ text đã strip LaTeX."""
    out: dict[str, str] = {}
    # 12(3):45--67  hoặc  12(3), 45-67
    m = re.search(
        r"\b(\d{1,4})\s*\((\d{1,3})\)\s*[:,]\s*(\d+(?:\s*[-–—]+\s*\d+)?)", text
    )
    if m:
        out["volume"], out["number"], out["pages"] = m.group(1), m.group(2), m.group(3)
        return out
    m = re.search(r"\bvol(?:ume)?\.?\s*(\d+)", text, re.I)
    if m:
        out["volume"] = m.group(1)
    # "Paper No." names an article. An issue number appears without that prefix.
    m = re.search(r"(?<!paper\s)(?<!article\s)\bno\.?\s*(\d+)", text, re.I)
    if m:
        out["number"] = m.group(1)
    m = re.search(r"\bpp?\.?\s*(\d+(?:\s*[-–—]+\s*\d+)?)", text, re.I)
    if m:
        out["pages"] = m.group(1)
    return out

_PROSE_VENUE = re.compile(
    r"\\(?:emph|textit)\s*(?=\{)|\{\s*\\(?:em|it|sl)\b",
)

_PROSE_INDICATOR = re.compile(
    r"\s*(?:\b(?:doi|PMID|arXiv)\s*:|\bAvailable\s+at\s*:|(?:\bURL\s+)?https?://)", re.I,
)

_COLLABORATION_BYLINE = re.compile(
    r"(?P<group>[^(),]{2,100}\b(?:collab(?:oration)?\.?|consortium|team))\s*\((?P<members>[^()]+)\)",
    re.I,
)

_AUTHOR_MATH_ACCENT = re.compile(r"\$\\(acute|grave|ddot)\{\s*(?:\\rm\s*)?([A-Za-z])\}\$")

_AUTHOR_ACCENT = {"acute": "\u0301", "grave": "\u0300", "ddot": "\u0308"}

def _prose_authors(raw: str, *, online: bool = False) -> dict[str, Any]:
    """Read one bounded author span and preserve the published name order."""
    text = _strip_latex_markup(raw).strip(" ,;:")
    text = _AUTHOR_MATH_ACCENT.sub(lambda m: normalize("NFC", m[2] + _AUTHOR_ACCENT[m[1]]), text)
    if collaboration := _COLLABORATION_BYLINE.fullmatch(text):
        members = _prose_authors(collaboration["members"]).get("authors", [])
        return {"authors": [collaboration["group"], *members]}
    if (
        _BLOCK_ORGANIZATION.search(text) or _AUTHOR_YEAR_INSTITUTION.search(text)
        or online and re.fullmatch(r"[A-Z][a-z]+[A-Z]\w+\.?", text)
    ):
        name = text.rstrip(".")
        return {"authors": [name], "author_text": "{" + name + "}"}
    more = bool(re.search(r"\bet\s+al\b", text, re.I))
    text = re.sub(r"(?:,\s*)?\bet\s+al\.?", "", text, flags=re.I).strip(" ,;")
    names = re.split(r"\s*(?:[,;]\s*(?:(?:and|&)\s+)?|\s+(?:and|&)\s+)\s*", text, flags=re.I)
    authors: list[str] = []
    for name in filter(None, names):
        # Rejoin initials or a spelled-out first name after an inverted surname.
        initials = re.fullmatch(_GIVEN_INITIALS, name)
        suffix = re.fullmatch(r"(?:Jr|Sr|II|III|IV)\.?", name)
        last = authors[-1] if authors else ""
        family = last and re.fullmatch(_FAMILY_WORD, last)
        if last and (initials or suffix or (family and name[0].isupper())):
            authors[-1] = f"{last}, {name}"
        else:
            authors.append(name)
    if not authors:
        return {}

    for name in authors:
        parts = name.split(", ")
        ordered = " ".join(reversed(parts[:2]))
        ordered = re.sub(r"^([A-Z])(?=\s)", r"\1.", ordered)
        if not looks_like_author_list(ordered) and not (
            len(authors) == 1 and _BLOCK_INSTITUTIONAL_AUTHOR.search(name.rstrip("."))
        ):
            return {}

    # Drop citation punctuation after a full surname without stripping initials.
    authors = [
        name if ", " in name and re.fullmatch(rf"(?:{_GIVEN_INITIALS}|Jr\.|Sr\.)", name.rsplit(", ", 1)[1])
        else re.sub(r"(?<=[^\W\d_]{2})\.$", "", name)
        for name in authors
    ]
    if more:
        authors.append("others")
    return {"authors": authors}
