"""Locate and parse original BibTeX files from papers/ without mixing versions.

The original reference_extractor.parse_bib_file uses a simple field regex that
cannot read titles with nested braces. This module preserves nested brace groups.
Only the Python standard library is required.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

# [SỬA] Nhận entry có số thứ tự hoặc dấu ngoặc kép đứng trước @ ở đầu dòng.
ENTRY_START_RE = re.compile(
    r'(?m)^[ \t]*(?:[0-9]+[ \t]*|"[ \t]*)?'
    r'(?P<header>@(?P<entry_type>[a-zA-Z][\w-]*)\s*[{(])'
)
FIELD_RE = re.compile(r"([a-zA-Z][\w-]*)\s*=\s*", re.ASCII)
SKIP_ENTRY_TYPES = {"comment", "preamble", "string"}
NOCITE_ALL_MAX_BYTES = 512 * 1024
NOCITE_ALL_MAX_ENTRIES = 500
MAX_LINES_PER_ENTRY = 5000


def _parse_group(s: str, open_idx: int) -> tuple[str, int] | None:
    """Return (body, next index) for braces or a parenthesized entry."""
    if open_idx >= len(s) or s[open_idx] not in "{(":
        return None
    opening = s[open_idx]
    closing = "}" if opening == "{" else ")"
    depth = 1
    idx = open_idx + 1
    start = idx
    # Quotes inside an explicitly braced field are literal text.
    while idx < len(s):
        ch = s[idx]
        if ch == "\\":
            idx += 2
            continue
        if ch == opening:
            depth += 1
        elif ch == closing:
            depth -= 1
            if depth == 0:
                return s[start:idx], idx + 1
        idx += 1
    return None


def _read_value(text: str, pos: int) -> tuple[str, int]:
    """Read BibTeX value (braced, quoted or bare), including simple # joins."""
    segments: list[str] = []
    n = len(text)
    while pos < n:
        while pos < n and text[pos].isspace():
            pos += 1
        if pos >= n:
            break
        if text[pos] == "{":
            parsed = _parse_group(text, pos)
            if parsed is None:
                return "".join(segments), n
            segment, pos = parsed
        elif text[pos] == '"':
            start = pos + 1
            pos += 1
            braces = 0
            while pos < n:
                ch = text[pos]
                if ch == "\\":
                    pos += 2
                    continue
                if ch == '"' and not braces:
                    break
                if ch == "{":
                    braces += 1
                elif ch == "}" and braces:
                    braces -= 1
                pos += 1
            segment = text[start:pos]
            pos = min(pos + 1, n)
        else:
            start = pos
            while pos < n and text[pos] not in ",#\n\r":
                pos += 1
            segment = text[start:pos].strip()
        segments.append(segment)
        while pos < n and text[pos].isspace():
            pos += 1
        if pos < n and text[pos] == "#":
            pos += 1
            continue
        break
    return "".join(segments).strip(), pos


def _parse_fields(body: str) -> dict[str, Any]:
    # body begins with "citation_key,"
    first_comma = body.find(",")
    if first_comma < 0:
        return {}
    pos = first_comma + 1
    fields: dict[str, Any] = {}
    n = len(body)
    while pos < n:
        while pos < n and (body[pos].isspace() or body[pos] == ","):
            pos += 1
        if pos >= n:
            break
        # Whole-line BibTeX % comments between fields.
        if body[pos] == "%":
            end = body.find("\n", pos)
            pos = n if end < 0 else end + 1
            continue
        m = FIELD_RE.match(body, pos)
        if m is None:
            # Move to next separator if unsupported formatting is encountered.
            nxt = body.find(",", pos)
            if nxt < 0:
                break
            pos = nxt + 1
            continue
        field = m.group(1).lower()
        value, pos = _read_value(body, m.end())
        if value:
            fields[field] = value
    return fields


def count_bib_entries_up_to(paths: list[Path], limit: int) -> int:
    """Stream `.bib` files and count non-metadata entries, stopping once `count > limit`."""
    count = 0
    for path in paths:
        with path.open("r", encoding="utf-8-sig", errors="replace") as handle:
            for line in handle:
                m = ENTRY_START_RE.match(line)
                if m is None:
                    continue
                if m.group("entry_type").lower() in SKIP_ENTRY_TYPES:
                    continue
                count += 1
                if count > limit:
                    return count
    return count


def _find_closing_delimiter(
    text: str,
    start_idx: int,
    opening: str,
    closing: str,
    depth: int,
    in_quote: bool,
    braces: int,
) -> tuple[int | None, int, bool, int]:
    """Scan an entry body while keeping field delimiters separate from the entry delimiter."""
    idx = start_idx
    while idx < len(text):
        ch = text[idx]
        if ch == "\\":
            idx += 2
            continue
        if ch == '"' and not braces:
            in_quote = not in_quote
        elif ch == "{":
            braces += 1
        elif ch == "}" and braces:
            braces -= 1
        elif not in_quote and not braces:
            if ch == "%":
                end_of_comment = text.find("\n", idx)
                if end_of_comment < 0:
                    break
                idx = end_of_comment
            elif ch == opening:
                depth += 1
            elif ch == closing:
                depth -= 1
                if depth == 0:
                    return idx, 0, in_quote, braces
        idx += 1
    return None, depth, in_quote, braces


def iter_papers_bib_file(
    path: Path,
    *,
    citation_keys: set[str] | None = None,
    stats: dict[str, int] | None = None,
) -> Iterator[dict[str, Any]]:
    """Stream BibTeX records with nested-brace field values, fast-skipping uncited entries."""
    wanted_folded = {k.casefold() for k in citation_keys} if citation_keys is not None else None
    if stats is not None:
        stats.setdefault("entries_seen", 0)
        stats.setdefault("entries_kept", 0)
        stats.setdefault("entries_skipped_uncited", 0)
        stats.setdefault("entries_malformed", 0)

    with path.open("r", encoding="utf-8-sig", errors="replace") as handle:
        pending_line: str | None = None

        def next_line() -> str | None:
            nonlocal pending_line
            if pending_line is not None:
                line_val = pending_line
                pending_line = None
                return line_val
            return handle.readline() or None

        while True:
            line = next_line()
            if line is None:
                break
            m = ENTRY_START_RE.match(line)
            if m is None:
                continue
            entry_type = m.group("entry_type").lower()
            if entry_type in SKIP_ENTRY_TYPES:
                continue

            header_chunk = line[m.start("header"):]
            open_offset = m.end() - 1 - m.start("header")
            opening = header_chunk[open_offset]
            closing = "}" if opening == "{" else ")"

            abandoned = False
            header_lines = 1
            while "," not in header_chunk[open_offset + 1:] and closing not in header_chunk[open_offset + 1:]:
                if header_lines >= MAX_LINES_PER_ENTRY:
                    abandoned = True
                    break
                nxt = next_line()
                if nxt is None:
                    abandoned = True
                    break
                if ENTRY_START_RE.match(nxt) is not None:
                    pending_line = nxt
                    abandoned = True
                    break
                header_chunk += nxt
                header_lines += 1
            if abandoned:
                continue

            after_open = header_chunk[open_offset + 1:]
            comma_rel = after_open.find(",")
            close_rel = after_open.find(closing)
            if comma_rel < 0 or (0 <= close_rel < comma_rel):
                continue
            raw_key = after_open[:comma_rel]
            if "%" in raw_key:
                raw_key = raw_key.split("%", 1)[0]
            citation_key = raw_key.strip()
            if not citation_key:
                continue

            if stats is not None:
                stats["entries_seen"] += 1

            if wanted_folded is not None and citation_key.casefold() not in wanted_folded:
                if stats is not None:
                    stats["entries_skipped_uncited"] += 1
                continue

            chunks = [header_chunk]
            close_in_chunk, depth, in_quote, braces = _find_closing_delimiter(
                header_chunk, open_offset + 1, opening, closing, depth=1, in_quote=False, braces=0,
            )
            entry_lines = header_lines
            while close_in_chunk is None and entry_lines < MAX_LINES_PER_ENTRY:
                nxt = next_line()
                if nxt is None:
                    break
                # Recover at the next header if the previous entry never closed.
                if ENTRY_START_RE.match(nxt):
                    pending_line = nxt
                    break
                chunks.append(nxt)
                entry_lines += 1
                close_in_chunk, depth, in_quote, braces = _find_closing_delimiter(
                    nxt, 0, opening, closing, depth=depth, in_quote=in_quote, braces=braces,
                )

            if close_in_chunk is None:
                if stats is not None:
                    stats["entries_malformed"] += 1
                continue

            if len(chunks) == 1:
                close_pos = close_in_chunk
            else:
                close_pos = sum(len(c) for c in chunks[:-1]) + close_in_chunk
            raw_entry = "".join(chunks)
            body = raw_entry[open_offset + 1:close_pos]
            raw_content = raw_entry[:close_pos + 1]

            fields = _parse_fields(body)
            authors_text = fields.pop("author", "")
            authors = [a.strip() for a in re.split(r"\s+and\s+", authors_text, flags=re.I) if a.strip()]
            raw_year = fields.pop("year", "")
            ym = re.search(r"\b(?:18|19|20)\d{2}\b", raw_year)
            entry: dict[str, Any] = dict(fields)
            if authors_text:
                entry["author_text"] = authors_text
                entry["authors"] = authors
            if ym:
                entry["year"] = int(ym.group())
            if entry.get("eprint") and str(entry.get("archiveprefix", "")).lower() == "arxiv":
                entry.setdefault("arxiv_id", entry["eprint"])
            entry.update({
                "citation_key": citation_key,
                "entry_type": entry_type,
                "source_file": str(path),
                "raw_content": raw_content,
            })
            if stats is not None:
                stats["entries_kept"] += 1
            yield entry


# [SỬA] Giữ API đọc toàn bộ; audit có thể dừng ngay ở entry đầu tiên.
def parse_papers_bib_file(
    path: Path,
    *,
    citation_keys: set[str] | None = None,
    stats: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Parse all selected records from a BibTeX source file."""
    return list(iter_papers_bib_file(path, citation_keys=citation_keys, stats=stats))


def _paper_variants(paper: str) -> list[str]:
    variants = [paper]
    m = re.fullmatch(r"(\d{4})[-.](\d{4,5})(.*)", paper)
    if m:
        variants += [f"{m[1]}-{m[2]}{m[3]}", f"{m[1]}.{m[2]}{m[3]}"]
    return list(dict.fromkeys(variants))


def _find_papers_files(papers_dir: Path, paper: str, version: str, suffix: str) -> list[Path]:
    """Find source files for the EXACT paper/version, never a sibling version.

    Supported:
      papers/PAPER/v1/**/{*.bib,*.bbl}
      papers/PAPER/{*.bib,*.bbl}                 (shared by versions)
      papers/PAPER/{bib,bibtex,references}/**/*  (shared)
      papers/PAPERv1/**/*, papers/PAPER_v1/**/*, papers/PAPER-v1/**/*
    """
    if not papers_dir.is_dir():
        return []
    files: set[Path] = set()
    variants = _paper_variants(paper)
    roots = [papers_dir / variant for variant in variants]
    version_roots = [papers_dir / f"{variant}{version}" for variant in variants]
    version_roots += [papers_dir / f"{variant}_{version}" for variant in variants]
    version_roots += [papers_dir / f"{variant}-{version}" for variant in variants]

    def add_from(folder: Path, recursive: bool) -> None:
        if not folder.is_dir():
            return
        candidates = folder.rglob('*') if recursive else folder.iterdir()
        files.update(path for path in candidates
                     if path.is_file() and path.suffix.lower() == suffix)

    for root in roots:
        if not root.is_dir():
            continue
        add_from(root / version, recursive=True)
        add_from(root, recursive=False)
        for shared in ('bib', 'bibtex', 'references'):
            add_from(root / shared, recursive=True)
    for root in version_roots:
        add_from(root, recursive=True)

    base = papers_dir.resolve()
    safe_files: list[Path] = []
    for path in files:
        try:
            path.resolve().relative_to(base)
        except ValueError:
            continue
        safe_files.append(path)
    return sorted(safe_files)


def find_papers_bib_files(papers_dir: Path, paper: str, version: str) -> list[Path]:
    """Return original .bib files from papers/ (unchanged public API)."""
    return _find_papers_files(papers_dir, paper, version, '.bib')


def find_papers_bbl_files(papers_dir: Path, paper: str, version: str) -> list[Path]:
    """NEW: Return .bbl files located INSIDE papers/, with version isolation."""
    return _find_papers_files(papers_dir, paper, version, '.bbl')
