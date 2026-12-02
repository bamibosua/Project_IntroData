"""Heuristic parser for free-form LaTeX \\bibitem contents.

There is no universal grammar for the text inside \\bibitem. This module
extracts high-confidence fields when possible and always preserves raw_content.
Uncertain fields are left as None rather than fabricated.
"""
from __future__ import annotations

import re
from typing import Any
from unicodedata import normalize

# [SỬA] Import theo cấu trúc package mới của pipeline.
from .reference_classify import classify_reference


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
_AAS_INITIALS = re.compile(r"\s*(?:[A-Z][.\s-]*){1,8}")
_AAS_ET_AL = re.compile(r"\s*et\s+al\.?")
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


def _is_aas_author_list(text: str) -> bool:
    # Tách theo dấu phẩy trước để regex không thử lại cả danh sách tác giả.
    parts = text.split(",")
    if _AAS_ET_AL.fullmatch(parts[-1]):
        parts.pop()
    return len(parts) >= 2 and len(parts) % 2 == 0 and all(
        family.strip() and _AAS_INITIALS.fullmatch(initials)
        for family, initials in zip(parts[::2], parts[1::2])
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
        if not _is_aas_author_list(author_text):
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
_AUTHOR_YEAR_INSTITUTION = re.compile(
    r"(?:Institute|Department|Centre|Center|Agency|Ministry)\s+(?:for|of)\s+\S",
    re.I,
)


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


def _author_year_title(text: str) -> str:
    # Drop citation punctuation while preserving a terminal acronym or question mark.
    title = text.strip(" ,:;")
    if title.endswith(".") and not re.search(r"\b(?:[A-Z]\.){1,}$", title):
        title = title[:-1].rstrip()
    return title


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
_BLOCK_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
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
_PAGE_LABEL = re.compile(rf"\b(?:pages|pp?\.?)\s+({_MANUAL_PAGES})", re.I)
_CONTAINER_PREFIX = re.compile(r"^in\s+(?:proc(?:eedings)?\.?\s+(?:of\s+)?)?", re.I)
_CONFERENCE_VENUE = re.compile(r"\b(?:conference|conf\.|workshop|symposium|symp\.)", re.I)
_EDITOR_PREFIX = re.compile(r"(?P<editors>.+?),\s*editors?,\s*", re.I)
_CONTAINER_ADDRESS = re.compile(
    rf",\s*(?P<address>[^\d,]+(?:,\s*[^\d,]+)+?),\s*(?:{_BLOCK_MONTH}\s+)?{_BLOCK_YEAR}[.\s]*$",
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
_BLOCK_ORGANIZATION = re.compile(r"\b(?:incorporated|inc\.?|corporation|corp\.?|ltd\.?|limited)\b", re.I)
_BLOCK_INSTITUTIONAL_AUTHOR = re.compile(
    r"\b(?:parliament|council|legislature|university|association|committee|department|"
    r"commission|bureau|agency|institute|foundation|times|press)$",
    re.I,
)
_BLOCK_CODE = re.compile(
    rf"^(?P<title>.+?\bcode of (?:ethics|conduct))\s*(?:\({_MANUAL_YEAR}\))?"
    rf"(?:,\s*(?P<section>section\s+.+?))?,\s*(?P<year>{_MANUAL_YEAR})\.?$", re.I,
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



# [THÊM] Đọc văn bản trong vùng References, kể cả khi tác giả không dùng \bibitem.
_PROSE_AUTHOR_YEAR = re.compile(
    rf"^(?P<authors>[^()]+?)\s*(?:\((?P<paren>{_MANUAL_YEAR})[a-z]?"
    rf"(?:,\s*{_BLOCK_MONTH}(?:\s+\d{{1,2}})?)?\)\s*[.,:]?"
    rf"|(?:,\s*|\s+|~)(?P<plain>{_MANUAL_YEAR})[a-z]?\.)\s*", re.S | re.I,
)
_PROSE_VENUE = re.compile(
    r"\\(?:emph|textit)\s*(?=\{)|\{\s*\\(?:em|it|sl)\b",
)
_PROSE_INDICATOR = re.compile(
    r"\s*(?:\b(?:doi|PMID|arXiv)\s*:|\bAvailable\s+at\s*:|(?:\bURL\s+)?https?://)", re.I,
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


_COLON_DATE = re.compile(rf"\((?:{_BLOCK_MONTH}\s+(?:\d{{1,2}}\s+)?)?(?P<year>{_BLOCK_YEAR})\)$", re.I)
_COLON_CONTAINER = re.compile(r"(?<=[.!?])\s+in:\s+", re.I)
_COLON_EDITORS = re.compile(r"\s+\(eds?\.?\)\s+", re.I)
_COLON_OPENREVIEW = re.compile(r"(?<=\.)\s+OpenReview\.net$", re.I)
_COLON_PREPRINT = re.compile(
    rf"(?<=[.!?])\s+(?P<journal>CoRR|arXiv(?:\s+preprint)?)\s+"
    rf"(?:abs/|(?:arXiv\s*:\s*)?)(?P<arxiv_id>{ARXIV_ID_PATTERN})$", re.I,
)
_COLON_JOURNAL_CUE = re.compile(r"\b(?:journals?|transactions?|letters|review)\b", re.I)
_COLON_JOURNAL_LOCATOR = re.compile(
    rf"\s+(?P<volume>{_MANUAL_VOLUME})(?:\s*\((?P<number>{_BLOCK_ISSUE})\))?"
    rf"\s*[, :]\s*(?P<pages>{_MANUAL_PAGES})$"
)


def _colon_conference(publication: str) -> dict[str, Any]:
    fields: dict[str, Any] = {"entry_type": "inproceedings"}
    # Editors appear immediately after "In:" in styles such as Springer LNCS.
    if marker := _COLON_EDITORS.search(publication):
        editors, remainder = _inverted_author_prefix(publication[:marker.start()])
        if editors and not remainder:
            fields["editor"] = " and ".join(editors)
            publication = publication[marker.end():]
    if locator := _PAGE_LABEL.search(publication):
        fields["pages"] = locator[1]
        imprint = publication[locator.end():].strip(" .,:;")
        if _extract_publisher(imprint, "book"):
            fields["publisher"] = imprint
        publication = publication[:locator.start()]
    if imprint := _COLON_OPENREVIEW.search(publication):
        fields["publisher"] = "OpenReview.net"
        publication = publication[:imprint.start()]
    fields["booktitle"] = publication.rstrip(" .,:;")
    return fields


def _parse_colon_byline_reference(raw: str) -> dict[str, Any] | None:
    # [THÊM] Chỉ dùng dấu hai chấm đầu tiên khi phần trước là danh sách họ và chữ cái đầu.
    byline, separator, body = raw.partition(":")
    if not separator or not body[:1].isspace():
        return None
    names = _strip_latex_markup(byline)
    authors, remaining = _inverted_author_prefix(names)
    fields: dict[str, Any] = {"authors": authors}
    if not authors or remaining:
        group = _read_group(byline.strip(), 0)
        if not (group and group[1] == len(byline.strip()) and (
            _AUTHOR_YEAR_INSTITUTION.search(names) or _BLOCK_INSTITUTIONAL_AUTHOR.search(names)
            or re.match(r"^(?:International )?Organi[sz]ation (?:for|of)\b", names)
        )):
            return None
        fields.update(authors=[names], author_text="{" + names + "}")

    # Remove identifiers before checking the publication date. parse_reference keeps their raw values.
    text = _strip_latex_markup(body)
    text = re.sub(r"\b(?:doi|url)\s*:\s*(?=10\.|https?://)", "", text, flags=re.I)
    text = DOI_RE.sub("", URL_RE.sub("", text)).rstrip(" .,:;")
    date = _COLON_DATE.search(text)
    if not date:
        return None
    fields["year"] = int(date["year"])
    text = text[:date.start()].rstrip(" ,;")
    if marker := _COLON_CONTAINER.search(text):
        title = _author_year_title(text[:marker.start()])
        publication = _colon_conference(text[marker.end():].strip())
        if title and publication["booktitle"]:
            return {**fields, **publication, "title": title}
    if marker := _COLON_PREPRINT.search(text):
        return {
            **fields, "title": _author_year_title(text[:marker.start()]),
            "entry_type": "article", "journal": marker["journal"], "arxiv_id": marker["arxiv_id"],
        }

    for boundary in _CLEAR_SENTENCE.finditer(text):
        journal = text[boundary.end():].strip().rstrip(".")
        locator = _COLON_JOURNAL_LOCATOR.search(journal)
        pages = _PAGE_LABEL.search(journal) if not locator else None
        details = {}
        if locator or pages:
            anchor = locator or pages
            journal = journal[:anchor.start()].rstrip(" .,:;")
            details = {key: value for key, value in locator.groupdict().items() if value} if locator else {"pages": pages[1]}
        # Reject a complete additional sentence while allowing abbreviated journal names.
        if (journal and (details or _COLON_JOURNAL_CUE.search(journal))
                and not re.search(r"[!?]|\b[^\W\d_]{6,}\.\s", journal)):
            return {
                **fields, **details, "title": _author_year_title(text[:boundary.end()].strip()),
                "entry_type": "article", "journal": journal,
            }

    title = _author_year_title(text.strip())
    if title and not _CLEAR_SENTENCE.search(title):
        return {**fields, "title": title}
    return None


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
            ("colon_byline", _parse_colon_byline_reference, raw),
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
