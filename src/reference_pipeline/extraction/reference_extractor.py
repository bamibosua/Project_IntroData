"""Extract raw references in all LaTeX formats (bibitem, amsrefs, reference, sections, bibtex, list environments)."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

# [SỬA] Import theo cấu trúc package mới của pipeline.
from .papers_bib_loader import ENTRY_START_RE as RAW_BIB_ENTRY_RE, parse_papers_bib_file

# 1. Regex cho \bibitem, \reference{key}, \refitem{key}
EXPLICIT_KEY_RE = re.compile(
    r"\\(?:bibitem|reference|refitem)\s*(?:\[(?P<label>[^\]]*)\]\s*)?\{(?P<key>[^{}]+)\}",
    flags=re.MULTILINE,
)

# [THÊM] Nhận \bibitem{} trong khối danh mục, kể cả khi có nhãn tùy chọn.
UNKEYED_BIBITEM_RE = re.compile(r"\\bibitem\s*(?:\[[^\]]*\]\s*)?\{\s*\}")
THEBIBLIOGRAPHY_RE = re.compile(
    r"\\begin\s*\{thebibliography\}(?P<body>.*?)\\end\s*\{thebibliography\}", re.DOTALL
)

# 2. Regex cho \harvarditem[abbrv]{full}{year}{key}
HARVARD_RE = re.compile(
    r"\\harvarditem\s*(?:\[[^\]]*\]\s*)?\{[^{}]*\}\s*\{[^{}]*\}\s*\{(?P<key>[^{}]+)\}",
    flags=re.MULTILINE,
)

# 3. Regex cho amsrefs: \bib{key}{type}{
AMSREFS_RE = re.compile(
    r"\\bib\s*\{(?P<key>[^{}]+)\}\s*\{(?P<type>[^{}]+)\}\s*\{",
    flags=re.MULTILINE,
)

# 4. Regex cho embedded BibTeX: @article{key, ...}
BIBTEX_ENTRY_RE = re.compile(
    r"@(?P<type>article|book|inproceedings|misc|phdthesis|mastersthesis|techreport|manual)\s*\{\s*(?P<key>[a-zA-Z0-9_:.\-]+)\s*,",
    flags=re.IGNORECASE | re.MULTILINE,
)

# Match standalone bibliography headings. A macro argument such as \bibliography{reference}
# or a chapter about reference frames must not open a free-text bibliography.
_REFERENCE_LABELS = r"(?:references?(?: and notes)?|bibliography|works cited|literature cited|reference list)"
# Allow common visual formatting around a standalone heading, including stacked font switches.
_REFERENCE_COMMAND = r"(?:chapter|[A-Za-z]*section(?:star)?|paragraph|textbf|textsc|centerline|centering)"
_REFERENCE_FONT = r"(?:\\(?:normalfont|bfseries|bf|large|Large|LARGE|huge|Huge)\b[ \t]*)*"
REF_HEADING_RE = re.compile(
    r"^[ \t]*(?:\\(?:noindent|centering|bigskip|medskip|smallskip|par)\b[ \t]*)*"
    rf"(?:(?:(?:\\{_REFERENCE_COMMAND}\*?(?:\[[^\]\n]*\])?[ \t]*)?\{{)"
    r"[ \t]*(?:\\texorpdfstring\s*\{\s*\\(?:textbf|textsc)\s*\{)?"
    rf"{_REFERENCE_FONT}(?P<wrapped>{_REFERENCE_LABELS}|(?:[\w.-]+[ \t]+){{1,3}}bibliography)[ \t]*:?[ \t]*\}}"
    rf"(?:\s*\}}\s*\{{\s*{_REFERENCE_LABELS}\s*\}}\s*\}})?"
    r"(?=[ \t]*(?:$|\\(?:label|medskip|bigskip|smallskip|par)\b|\\\\))"
    r"|\\begin\s*\{references\*?\}"
    rf"|(?P<plain>{_REFERENCE_LABELS})[ \t]*:?[ \t]*$"
    r"|\\(?:references?|bibliographytitle)[ \t]*$)",
    re.IGNORECASE | re.MULTILINE,
)
_REFERENCE_SECTION_END = re.compile(
    r"^[ \t]*(?:\\(?:clearpage|newpage)\b[ \t]*)?\\(?:chapter|[A-Za-z]*section(?:star)?|paragraph|"
    r"appendix(?:Divider|Section(?:First)?)?|bibliography|printbibliography|end\s*\{(?:document|references\*?)\}|"
    r"begin\s*\{(?:IEEEbiography(?:nophoto)?|biograph(?:y|ies))\})(?=\*|\s|\{|$)"
    r"|^[ \t]*\\(?:textbf|textsc|centerline)\s*\{[^{}\n]*"
    r"(?:supplementary materials?|supplementary information|appendix|acknowledg(?:e)?ments?)\}\s*$",
    re.IGNORECASE | re.MULTILINE,
)
_AUTHOR_BIOGRAPHY = re.compile(
    r"\\begin\s*\{(?P<env>IEEEbiography(?:nophoto)?|biograph(?:y|ies))\}"
    r".*?\\end\s*\{(?P=env)\}", re.IGNORECASE | re.DOTALL,
)
_BIBLIOGRAPHIC_DETAIL = re.compile(
    r"\b10\.\d{4,9}/\S+|\barXiv\s*:\s*(?:\d{4}\.\d{4,5}|[\w.-]+/\d{7})"
    r"|\b(?:vol|pp|no)\.?\s*\d+|\b\d{1,5}\s*\(\d{1,4}\)"
    r"|\b\d+\s*[-\u2013\u2014]+\s*\d+\s*\((?:18|19|20)\d{2}\)"
    r"|\b(?:18|19|20)\d{2}\b[^\n]{0,35}\d+\s*[-\u2013\u2014]+\s*\d+"
    r"|\b\d+(?:\s*\(\d+\))?\s*[,;:]?\s*\(?\b(?:18|19|20)\d{2}\b"
    r"|https?://[^\s{}]+",
    re.IGNORECASE,
)


def iter_reference_sections(text: str):
    for head in REF_HEADING_RE.finditer(text):
        next_section = _REFERENCE_SECTION_END.search(text, head.end())
        next_bibliography = REF_HEADING_RE.search(text, head.end())
        end = min((boundary.start() for boundary in (next_section, next_bibliography) if boundary), default=len(text))
        yield head, text[head.end():end]


# 6. Regex nhận diện môi trường danh sách (list environments)
LIST_ENV_RE = re.compile(
    r"\\begin\s*\{(enumerate|description|itemize|list|thebibliography|references|biblist)\*?\}(.*?)\\end\s*\{\1\*?\}",
    flags=re.DOTALL | re.IGNORECASE,
)

ITEM_RE = re.compile(r"\\item\b(?:\s*\[(?P<label>(?:\{[^{}]*\}|[^\]{}])*)\])?", flags=re.MULTILINE)


# [THÊM] BibLaTeX/Biber lưu entry và metadata bằng các lệnh TeX riêng.
BIBLATEX_ENTRY_RE = re.compile(
    r"(?m)^[ \t]*\\entry\s*\{(?P<key>[^{}]+)\}\s*\{(?P<type>[^{}]+)\}"
)
BIBLATEX_FIELD_RE = re.compile(r"(?m)^[ \t]*\\field\{([A-Za-z]+)\}\s*\{")
BIBLATEX_VERB_RE = re.compile(
    r"(?m)^[ \t]*\\verb\{([A-Za-z]+)\}[ \t]*\n"
    r"[ \t]*\\verb[ \t]+([^\n]*)\n[ \t]*\\endverb\b"
)
BIBLATEX_AUTHOR_RE = re.compile(r"(?m)^[ \t]*\\name\{author\}\{\d+\}\s*\{")
BIBLATEX_NAME_PART_RE = re.compile(r"\b(given|prefix|family|suffix)\s*=\s*\{")
BIBLATEX_FIELDS = {
    "title", "year", "date", "journal", "booktitle", "publisher", "volume",
    "number", "pages", "address", "edition", "doi", "url", "eprint",
    "archiveprefix", "primaryclass",
}
BIBLATEX_FIELD_ALIASES = {
    "journaltitle": "journal", "eprinttype": "archiveprefix", "eprintclass": "primaryclass",
}


# INSPIRE puts DOI and arXiv metadata in dedicated comments inside bibitems.
# Preserve just these values when extracting references from an active bibliography.
_BIB_METADATA_COMMENT_RE = re.compile(
    r"^[ \t]*%[ \t]*(?:"
    r"(?P<doi>doi\s*:\s*10\.\d{4,9}/[-._;()/:A-Z0-9]+)"
    r"|\[\s*(?P<arxiv>arxiv\s*:\s*(?:\d{4}\.\d{4,5}|[a-z][a-z.-]*/\d{7})(?:v\d+)?)"
    r"(?=\s*\[|\s*\]))",
    re.IGNORECASE,
)
_BIB_BOUNDARY_RE = re.compile(r"\\(begin|end)\s*\{thebibliography\}")
_LATEX_COMMENT_START = re.compile(r"(?<!\\)(?:\\\\)*%")
_LITERAL_URL_ARGUMENT = re.compile(r"\\(?:url|nolinkurl|href|path)\s*\{https?://[^{}\n]*\}", re.I)
_URL_PERCENT_ESCAPE = re.compile(r"%[0-9a-f]{2}", re.I)


def remove_latex_comments(text: str, *, keep_bib_metadata: bool = False) -> str:
    """Remove unescaped % comments while preserving escaped \\%."""
    cleaned_lines = []
    bibliography_active = False
    for line in text.splitlines():
        match = _LATEX_COMMENT_START.search(line)
        if match and _URL_PERCENT_ESCAPE.match(line, match.end() - 1):
            # A literal URL argument can contain %20 and similar encoded bytes.
            # A real TeX comment after the closing brace still ends the line.
            spans = [url.span() for url in _LITERAL_URL_ARGUMENT.finditer(line)]
            match = next((
                marker for marker in _LATEX_COMMENT_START.finditer(line, match.start())
                if not (
                    _URL_PERCENT_ESCAPE.match(line, marker.end() - 1)
                    and any(start <= marker.start() < end for start, end in spans)
                )
            ), None)
        if match:
            metadata = _BIB_METADATA_COMMENT_RE.match(line) if bibliography_active else None
            line = (metadata["doi"] or metadata["arxiv"]) if metadata else line[:match.start()]
        if keep_bib_metadata:
            for boundary in _BIB_BOUNDARY_RE.finditer(line):
                bibliography_active = boundary[1] == "begin"
        cleaned_lines.append(line)
    return "\n".join(cleaned_lines)


def read_balanced_group(s: str, start_pos: int) -> tuple[str | None, int]:
    """Đọc khối ngoặc {...} cân bằng bắt đầu từ start_pos."""
    if not s.startswith("{", start_pos):
        return None, len(s)
    # [SỬA] Bỏ qua cả hai ký tự của \{, \} và \\ khi đọc nhóm TeX.
    depth = 1
    pos = start_pos + 1
    while pos < len(s):
        if s[pos] == "\\":
            pos += 2
            continue
        if s[pos] == "{":
            depth += 1
        elif s[pos] == "}":
            depth -= 1
            if depth == 0:
                return s[start_pos + 1:pos], pos + 1
        pos += 1
    return None, len(s)


def _biblatex_authors(body: str) -> list[str]:
    match = BIBLATEX_AUTHOR_RE.search(body)
    if not match:
        return []
    _, start = read_balanced_group(body, match.end() - 1)
    while start < len(body) and body[start].isspace():
        start += 1
    names, _ = read_balanced_group(body, start)
    if names is None:
        return []

    authors = []
    # [THÊM] Đọc từng nhóm tên để giữ thứ tự và dấu LaTeX.
    remaining = remove_latex_comments(names).lstrip()
    while remaining.startswith("{"):
        name, pos = read_balanced_group(remaining, 0)
        if name is None:
            break
        parts = {}
        for component in BIBLATEX_NAME_PART_RE.finditer(name):
            value, _ = read_balanced_group(name, component.end() - 1)
            if value:
                parts[component.group(1)] = value.strip()
        author = " ".join(parts[field] for field in ("given", "prefix", "family", "suffix") if field in parts)
        if author:
            authors.append(author)
        remaining = remaining[pos:].lstrip()
    return authors


def _extract_biblatex(text: str, source_file: str) -> list[dict[str, Any]]:
    entries = []
    headers = list(BIBLATEX_ENTRY_RE.finditer(text))
    for index, header in enumerate(headers):
        end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
        body = text[header.end():end].split(r"\endentry", 1)[0]
        fields = {}
        for match in BIBLATEX_FIELD_RE.finditer(body):
            key = BIBLATEX_FIELD_ALIASES.get(match.group(1), match.group(1))
            if key in BIBLATEX_FIELDS:
                value, _ = read_balanced_group(body, match.end() - 1)
                if value:
                    fields[key] = value.strip()
        # [THÊM] URL, DOI và eprint dạng \verb cần giữ nguyên dấu %.
        for match in BIBLATEX_VERB_RE.finditer(body):
            key = match.group(1)
            if key in {"doi", "url", "eprint"}:
                fields[key] = match.group(2).strip()
        date = fields.pop("date", "")
        year = re.search(r"\b\d{4}\b", fields.pop("year", "") or date)
        if year:
            fields["year"] = int(year.group())
        if "pages" in fields:
            fields["pages"] = re.sub(r"\\bibrangedash\s*", "--", fields["pages"])
        authors = _biblatex_authors(body)
        if authors:
            fields["authors"] = authors
            fields["author_text"] = " and ".join(authors)
        entries.append({
            **fields, "citation_key": header.group("key").strip(),
            "entry_type": header.group("type").lower(),
            "raw_content": body.strip(), "source_file": source_file,
        })
    return entries


def parse_amsrefs_fields(body: str) -> dict[str, Any]:
    """Trích xuất các trường từ khối nội dung amsrefs."""
    fields: dict[str, Any] = {}
    authors: list[str] = []
    pos = 0
    while pos < len(body):
        m = re.search(r"([a-zA-Z_]+)\s*=\s*\{", body[pos:])
        if not m:
            break
        key = m.group(1).lower()
        brace_start = pos + m.end() - 1
        val, next_pos = read_balanced_group(body, brace_start)
        if val is not None:
            val_clean = val.strip()
            if key == "author":
                authors.append(val_clean)
            elif key == "date":
                fields["date"] = val_clean
                m_year = re.search(r"\b(19|20)\d{2}\b", val_clean)
                if m_year:
                    fields["year"] = int(m_year.group(0))
            elif key == "place":
                fields["address"] = val_clean
            elif key == "book":
                fields["booktitle"] = val_clean
            # [SỬA] Chỉ trường arxiv là ID arXiv tường minh. Giữ eprint theo tên gốc.
            elif key == "arxiv":
                fields["arxiv_id"] = val_clean
            else:
                fields[key] = val_clean
            pos = next_pos
        else:
            break
    if authors:
        fields["authors"] = authors
        fields["author_text"] = " and ".join(authors)
    return fields


def parse_bibtex_fields(body: str) -> dict[str, Any]:
    """Trích xuất các trường từ khối BibTeX thuần."""
    fields: dict[str, Any] = {}
    for m in re.finditer(r'([a-zA-Z_]+)\s*=\s*(?:\{([^{}]*)\}|"([^"]*)"|([0-9]+))', body):
        k = m.group(1).lower()
        v = (m.group(2) or m.group(3) or m.group(4) or "").strip()
        if k == "author":
            fields["author_text"] = v
            fields["authors"] = [a.strip() for a in re.split(r"\s+and\s+", v, flags=re.I) if a.strip()]
        elif k == "year":
            m_year = re.search(r"\b(19|20)\d{2}\b", v)
            if m_year:
                fields["year"] = int(m_year.group(0))
        else:
            fields[k] = v
    return fields


def parse_bib_file(bib_path: str | Path) -> list[dict[str, Any]]:
    """Đọc và parse toàn bộ entries từ một file .bib có sẵn."""
    text = Path(bib_path).read_text(encoding="utf-8", errors="replace")
    entries = []
    entry_start_re = re.compile(r"@([a-zA-Z]+)\s*\{\s*([^{},\s]+)\s*,", re.MULTILINE)

    for m in entry_start_re.finditer(text):
        entry_type = m.group(1).lower()
        key = m.group(2).strip()
        brace_pos = text.find("{", m.start())
        if brace_pos == -1:
            continue
        body, _ = read_balanced_group(text, brace_pos)
        if body is None:
            continue

        fields = parse_bibtex_fields(body)
        fields["citation_key"] = key
        fields["entry_type"] = entry_type
        fields["raw_content"] = f"@{entry_type}{{{key},\n{body}\n}}"
        fields["source_file"] = str(bib_path)
        entries.append(fields)

    return entries


def _generate_key_from_text(author_part: str, content: str, fallback_idx: int) -> str:
    """Tự động sinh citation_key dạng authorYEAR từ text."""
    m_year = re.search(r"\b((?:19|20)\d{2})\b", content) or re.search(r"\b((?:19|20)\d{2})\b", author_part)
    year = m_year.group(1) if m_year else ""

    first_author = ""
    # Tìm họ đầu tiên
    clean_author = re.sub(r"[{}\\]", "", author_part)
    words = clean_author.replace(",", " ").split()
    for w in words:
        w_clean = re.sub(r"[^a-zA-Z]", "", w)
        if len(w_clean) > 2 and w_clean.lower() not in {"the", "and", "vol", "pp", "eds", "collab", "gaia"}:
            first_author = w_clean.lower()
            break

    if not first_author:
        # Thử lấy từ content
        for w in re.sub(r"[{}\\]", "", content).replace(",", " ").split()[:6]:
            w_clean = re.sub(r"[^a-zA-Z]", "", w)
            if len(w_clean) > 2 and w_clean.lower() not in {"the", "and", "vol", "pp", "eds", "item"}:
                first_author = w_clean.lower()
                break

    if first_author and year:
        return f"{first_author}{year}"
    elif first_author:
        return f"{first_author}_{fallback_idx}"
    return f"ref_{fallback_idx}"


def find_unkeyed_bibitems(text: str) -> list[tuple[re.Match[str], int]]:
    """Find empty-key bibitems and their enclosing bibliography end offsets."""
    if not UNKEYED_BIBITEM_RE.search(text):
        return []
    return [
        (match, block.end("body"))
        for block in THEBIBLIOGRAPHY_RE.finditer(text)
        for match in UNKEYED_BIBITEM_RE.finditer(text, block.start("body"), block.end("body"))
    ]


def _literal_tex_aliases(text: str, target: str, definers: set[str]) -> set[str]:
    """Read aliases whose complete replacement is a single TeX command."""
    commands = "|".join(sorted(map(re.escape, definers)))
    literal = re.escape("\\" + target)
    pattern = re.compile(
        rf"\\let\s*\\(?P<let>[A-Za-z]+)\s*=?\s*{literal}(?![A-Za-z])"
        rf"|\\def\s*\\(?P<definition>[A-Za-z]+)\s*\{{\s*{literal}\s*\}}"
        rf"|\\(?:{commands})(?![A-Za-z])\s*(?:\{{\s*)?\\(?P<command>[A-Za-z]+)"
        rf"\s*\}}?\s*\{{\s*{literal}\s*\}}",
    )
    return {next(name for name in match.groups() if name) for match in pattern.finditer(text)}


def _expand_bibitem_aliases(text: str) -> str:
    # Read literal definitions only. Expand a known alias inside the bibliography.
    bibliography = THEBIBLIOGRAPHY_RE.search(text)
    if bibliography is None:
        return text
    preamble = text[:bibliography.start()]
    if r"\bibitem" not in preamble:
        return text
    definers = {"newcommand", "renewcommand", "providecommand"}
    definers.update(_literal_tex_aliases(preamble, "newcommand", definers))
    aliases = _literal_tex_aliases(preamble, "bibitem", definers)
    if not aliases:
        return text
    item = re.compile(r"\\(?:" + "|".join(sorted(map(re.escape, aliases))) + r")(?![A-Za-z])(?=\s*[\[{])")
    return THEBIBLIOGRAPHY_RE.sub(lambda block: item.sub(lambda _: r"\bibitem", block[0]), text)


def _extract_explicit_macro(text: str, source_file: str) -> list[dict[str, Any]]:
    """Trích xuất các lệnh có citation key tường minh: \\bibitem, \\reference{key}, \\refitem, \\harvarditem."""
    # [SỬA] Dùng cả mục không có key làm ranh giới, kể cả với danh mục trộn hai kiểu.
    unkeyed_items = find_unkeyed_bibitems(text)
    unkeyed_ends = {match.start(): end for match, end in unkeyed_items}
    matches = [match for match in EXPLICIT_KEY_RE.finditer(text) if match.start() not in unkeyed_ends]
    harvard_matches = list(HARVARD_RE.finditer(text))
    all_matches = sorted(
        matches + harvard_matches + [match for match, _ in unkeyed_items],
        key=lambda match: match.start(),
    )
    if not all_matches:
        return []

    results: list[dict[str, Any]] = []
    for i, match in enumerate(all_matches):
        end = all_matches[i + 1].start() if i + 1 < len(all_matches) else len(text)
        if match.start() in unkeyed_ends:
            end = min(end, unkeyed_ends[match.start()])
            raw = text[match.end():end].strip()
            if raw:
                # [THÊM] Giữ nội dung viết tay và sinh key ổn định khi tác giả để trống.
                from .manual_reference_extractor import build_manual_reference

                results.append(build_manual_reference(raw, None, source_file))
            continue
        key = match.group("key").strip()
        closing = text.find(r"\end{thebibliography}", match.end(), end)
        if closing != -1:
            end = closing
        raw = text[match.end():end].strip()
        result = {
            "citation_key": key,
            "raw_content": raw,
            "source_file": source_file,
        }
        if label := match.groupdict().get("label"):
            result["citation_label"] = label
        results.append(result)
    return results


def _extract_amsrefs(text: str, source_file: str) -> list[dict[str, Any]]:
    """Trích xuất \\bib{key}{type}{...} trong amsrefs."""
    results: list[dict[str, Any]] = []
    for m in AMSREFS_RE.finditer(text):
        key = m.group("key").strip()
        entry_type = m.group("type").strip().lower()
        body, _ = read_balanced_group(text, m.end() - 1)
        fields = parse_amsrefs_fields(body or "")
        fields["citation_key"] = key
        fields["entry_type"] = entry_type
        fields["raw_content"] = body or ""
        fields["source_file"] = source_file
        results.append(fields)
    return results


def _extract_embedded_bibtex(text: str, source_file: str) -> list[dict[str, Any]]:
    """Trích xuất khối BibTeX trực tiếp nếu tác giả nhúng thẳng vào TeX."""
    results: list[dict[str, Any]] = []
    for m in BIBTEX_ENTRY_RE.finditer(text):
        key = m.group("key").strip()
        entry_type = m.group("type").strip().lower()
        # [SỬA] Đọc từ ngoặc mở của cả entry để lấy đủ eprint và primaryClass.
        brace_start = text.index("{", m.start(), m.end())
        body, _ = read_balanced_group(text, brace_start)
        fields = parse_bibtex_fields(body or "")
        fields["citation_key"] = key
        fields["entry_type"] = entry_type
        fields["raw_content"] = body or ""
        fields["source_file"] = source_file
        results.append(fields)
    return results


def _extract_list_environments(text: str, source_file: str) -> list[dict[str, Any]]:
    """Read generic lists only within a bibliography section."""
    explicit_envs = {"thebibliography", "references", "biblist"}
    explicit_lists = [m for m in LIST_ENV_RE.finditer(text) if m[1].lower() in explicit_envs]
    # Read every list in annotated bibliographies, including lists separated by prose.
    scoped_lists = [
        m for _, block in iter_reference_sections(text)
        for m in LIST_ENV_RE.finditer(block) if m[1].lower() not in explicit_envs
    ]
    results: list[dict[str, Any]] = []
    for m_list in explicit_lists + scoped_lists:
        body = m_list[2]
        matches = list(ITEM_RE.finditer(body))
        if m_list[1].lower() not in explicit_envs and not _BIBLIOGRAPHIC_DETAIL.search(body):
            continue
        for i, match in enumerate(matches):
            label = (match.group("label") or "").strip()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
            raw = body[match.end():end].strip()
            # The list is inside a bounded reference region. Preserve every
            # nonempty item, including entries which omit several fields.
            if not raw:
                continue
            results.append({
                "citation_key": _generate_key_from_text(label, raw, len(results) + 1),
                "raw_content": raw,
                "source_file": source_file,
            })
    return results


def _extract_aas_references(text: str, source_file: str) -> list[dict[str, Any]]:
    """Trích xuất các lệnh \\reference ... không có ngoặc nhọn (kiểu AAS)."""
    env_m = re.search(r"\\begin\s*\{(?:references|thebibliography)\}(.*?)\\end\s*\{(?:references|thebibliography)\}", text, re.DOTALL | re.I)
    target_text = env_m.group(1) if env_m else ""
    if not target_text or r"\reference" not in target_text:
        return []

    parts = re.split(r"\\reference\b", target_text)
    results = []
    for idx, p in enumerate(parts[1:], 1):
        content = p.strip()
        if len(content) < 15:
            continue
        key = _generate_key_from_text("", content, idx)
        results.append({
            "citation_key": key,
            "raw_content": content,
            "source_file": source_file,
        })
    return results


def _extract_section_references(text: str, source_file: str) -> list[dict[str, Any]]:
    """Read numbered entries in bounded sections, keeping the original LaTeX punctuation."""
    label = re.compile(r"^[ \t]*(?:\\noindent[ \t]*)?(?:\[\s*\d+\s*\]|\d+\.|\(\s*\d+\s*\))[ \t]+", re.M)
    results = []
    for _, section in iter_reference_sections(text):
        labels = list(label.finditer(section))
        for i, start in enumerate(labels):
            stop = labels[i + 1].start() if i + 1 < len(labels) else len(section)
            raw = section[start.end():stop].strip()
            if not _BIBLIOGRAPHIC_DETAIL.search(raw):
                continue
            results.append({
                "citation_key": _generate_key_from_text("", raw, len(results) + 1),
                "raw_content": raw,
                "source_file": source_file,
            })
    return results


_ACCENT_ALIAS_DEFINITION = re.compile(
    r"\\(?:def\s*\\(?P<def_name>[A-Za-z]+)|"
    r"(?:newcommand|renewcommand|providecommand)\s*\{\s*\\(?P<new_name>[A-Za-z]+)\s*\})\s*(?=\{)"
)
_ACCENT_ALIAS_BODY = re.compile(
    r"""\\(?:['\x60"^~=\.]|[cv](?=\s|\{))\s*(?:\{(?:\\[ij]|[A-Za-z])\}|\\[ij]|[A-Za-z])"""
)


def _read_accent_aliases(text: str) -> dict[str, str]:
    # Handle only zero-argument aliases for one accented letter. Do not evaluate TeX.
    aliases = {}
    for match in _ACCENT_ALIAS_DEFINITION.finditer(text):
        value, _ = read_balanced_group(text, match.end())
        if value and _ACCENT_ALIAS_BODY.fullmatch(value.strip()):
            aliases[match["def_name"] or match["new_name"]] = value.strip()
    return aliases


_BIB_MACRO_DECL = re.compile(
    r"\\(?:newcommand|renewcommand|providecommand)\s*\{\s*\\(?P<name>[A-Za-z]+)\s*\}"
    r"\s*\[(?P<arity>[13])\]\s*(?=\{)"
)
_BIB_JOURNAL_TEMPLATE = re.compile(
    r"\\(?:it|em)\s+(?P<journal>[^\\#]+?)\s+\\(?:bf|bfseries)\s*(?P<section>[A-Z]?)#1\s*"
    r"(?:\((?P<first>19|20)?#3\)\s*#2|#2\s*\((?P<last>19|20)?#3\))"
)
_BIB_ARCHIVE_TEMPLATE = re.compile(r"\\tt\s+([a-z][a-z.-]*)/#1")


def _read_bibliography_macros(preamble: str) -> dict[str, dict]:
    # Interpret only literal journal/volume/page/year and archive/id templates.
    # Arguments are checked when a bibitem uses the macro.
    templates = {}
    for declaration in _BIB_MACRO_DECL.finditer(preamble):
        value, _ = read_balanced_group(preamble, declaration.end())
        if not value:
            continue
        flat = " ".join(value.replace("{", "").replace("}", "").split())
        if declaration["arity"] == "3" and (match := _BIB_JOURNAL_TEMPLATE.fullmatch(flat)):
            journal = " ".join(filter(None, (match["journal"].strip(), match["section"])))
            templates[declaration["name"]] = {"journal": journal, "century": match["first"] or match["last"] or ""}
        elif declaration["arity"] == "1" and (archive := _BIB_ARCHIVE_TEMPLATE.fullmatch(flat)):
            templates[declaration["name"]] = {"archive": archive[1]}
    return templates


def extract_bibitems(tex_path: str | Path) -> list[dict[str, Any]]:
    """
    Trích xuất toàn bộ references từ file merged.tex hỗ trợ mọi định dạng:
    1. \\bibitem, \\reference{key}, \\refitem, \\harvarditem
    2. amsrefs: \\bib{key}{type}{...}
    3. Embedded BibTeX: @article{key, ...}
    4. List environments: \\begin{enumerate}, \\begin{description}, \\begin{itemize}
    5. AAS style: \\reference ...
    6. Fallback: Free-form text under Reference headings
    """
    tex_path = Path(tex_path)
    text = tex_path.read_text(encoding="utf-8-sig", errors="replace")
    is_bbl = tex_path.suffix.lower() == ".bbl"
    # [THÊM] BibLaTeX dùng entry có cấu trúc để lưu các trường của reference.
    embedded_biblatex = bool(re.search(r"(?m)^[ \t]*\\datalist(?:\[|\{)", text))
    if (is_bbl or embedded_biblatex) and (biblatex_refs := _extract_biblatex(text, str(tex_path))):
        return biblatex_refs
    text = remove_latex_comments(text, keep_bib_metadata=True)
    # Keep line numbers stable while excluding the author's bio and its publication years.
    text = _AUTHOR_BIOGRAPHY.sub(lambda m: "\n" * m[0].count("\n"), text)

    # 1. Explicit macro
    explicit_refs = _extract_explicit_macro(_expand_bibitem_aliases(text), str(tex_path))
    if explicit_refs:
        preamble = text.split(r"\begin{document}", 1)[0]
        aliases = _read_accent_aliases(preamble)
        macros = _read_bibliography_macros(preamble)
        # Detect AAS bibliography wrappers before stripping the journal macros.
        aas_bibliography = is_bbl and bool(re.search(
            r"\\(?:providecommand|newcommand|renewcommand)\s*\{\s*\\dodoi\s*\}", preamble,
        ))
        for ref in explicit_refs:
            if aas_bibliography:
                ref["aas_bibliography"] = True
            if aliases:
                ref["accent_aliases"] = aliases
            if macros:
                ref["bibliography_macros"] = macros
        return explicit_refs

    # 2. amsrefs
    ams_refs = _extract_amsrefs(text, str(tex_path))
    if ams_refs:
        return ams_refs

    # [THÊM] Một số file .bbl chứa BibTeX thô, gồm cả kiểu @inbook.
    if is_bbl and RAW_BIB_ENTRY_RE.search(text):
        if raw_bib_refs := parse_papers_bib_file(tex_path):
            return raw_bib_refs

    # 3. Embedded BibTeX
    bibtex_refs = _extract_embedded_bibtex(text, str(tex_path))
    if bibtex_refs:
        return bibtex_refs

    # 4. List environments (enumerate, description, itemize)
    list_refs = _extract_list_environments(text, str(tex_path))
    if list_refs:
        return list_refs

    # 5. AAS style
    aas_refs = _extract_aas_references(text, str(tex_path))
    if aas_refs:
        return aas_refs

    # [THÊM] Bắt CSL, bibentry và danh mục viết tay trước fallback văn bản cũ.
    # Import tại đây vì extractor mới dùng chung hàm đọc ngoặc LaTeX.
    from .manual_reference_extractor import extract_manual_references

    manual_refs = extract_manual_references(text, str(tex_path))
    if manual_refs:
        return manual_refs

    # 6. Free-form text under Reference headings
    sec_refs = _extract_section_references(text, str(tex_path))
    if sec_refs:
        return sec_refs

    return []
