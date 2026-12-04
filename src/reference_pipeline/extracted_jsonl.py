r"""Combine per-publication BibTeX files from reference_output into one JSONL.

Compatible with the BibTeX format emitted by src/reference_pipeline/exporting/reference_exporter.py.
No extra packages required (Python 3.10+). Does not deduplicate across papers.

Run from your project directory:
    python .\Project_IntroData\src\reference_pipeline\extracted_jsonl.py \
        --root .\reference_output --output .\bibtex.jsonl
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

# [SỬA] Hỗ trợ chạy file trực tiếp và import qua package reference_pipeline.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "reference_pipeline"


from .exporting.reference_output_layout import iter_paper_output_dirs

# Chỉ nhận BibTeX entries ở đầu dòng, không lấy dấu @ trong URL hoặc email.
ENTRY_START = re.compile(r"(?m)^[ \t]*@\s*([A-Za-z][A-Za-z0-9_]*)\s*([({])")
FIELD_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_:-]*")
IGNORE_TYPES = {"comment", "preamble", "string"}


class BibParseError(ValueError):
    pass


def _group(text: str, start: int, opener: str = "{") -> tuple[str, int]:
    """Read a balanced {...} / (...) group, preserving inner LaTeX braces."""
    closer = "}" if opener == "{" else ")"
    if start >= len(text) or text[start] != opener:
        raise BibParseError(f"Expected {opener!r} at offset {start}")
    depth = 0
    brace_depth = 0
    in_quote = False
    i = start
    while i < len(text):
        ch = text[i]
        if ch == "\\":  # Skip escaped delimiters, e.g. \\{ and \\}
            i += 2
            continue
        if opener == "{":
            # Quoted text at top level can contain literal '}' characters.
            if ch == '"' and depth == 1:
                in_quote = not in_quote
            elif not in_quote:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        return text[start + 1:i], i + 1
        else:
            if ch == '"' and brace_depth == 0:
                in_quote = not in_quote
            elif not in_quote:
                if ch == "{":
                    brace_depth += 1
                elif ch == "}" and brace_depth:
                    brace_depth -= 1
                elif brace_depth == 0:
                    if ch == "(":
                        depth += 1
                    elif ch == ")":
                        depth -= 1
                        if depth == 0:
                            return text[start + 1:i], i + 1
        i += 1
    raise BibParseError(f"Unbalanced BibTeX group starting at offset {start}")


def _quoted(text: str, start: int) -> tuple[str, int]:
    i = start + 1
    while i < len(text):
        if text[i] == "\\":
            i += 2
        elif text[i] == '"':
            return text[start + 1:i], i + 1
        else:
            i += 1
    raise BibParseError("Unclosed quoted BibTeX value")


def _skip_delimiters(text: str, pos: int) -> int:
    while pos < len(text):
        if text[pos].isspace() or text[pos] == ",":
            pos += 1
        elif text[pos] == "%" and (pos == 0 or text[pos - 1] != "\\"):
            end = text.find("\n", pos)
            pos = len(text) if end == -1 else end + 1
        else:
            break
    return pos


def _field_value(text: str, pos: int) -> tuple[str, int]:
    """Parse standard {value}, \"value\", bare integers and # concatenation."""
    chunks: list[str] = []
    while True:
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos >= len(text):
            raise BibParseError("Missing BibTeX field value")
        if text[pos] == "{":
            part, pos = _group(text, pos)
        elif text[pos] == '"':
            part, pos = _quoted(text, pos)
        else:
            start = pos
            while pos < len(text) and text[pos] not in ",#=\r\n\t ":
                pos += 1
            part = text[start:pos]
            if not part:
                raise BibParseError(f"Invalid BibTeX field value at offset {pos}")
        chunks.append(part)
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos >= len(text) or text[pos] != "#":
            return "".join(chunks).strip(), pos
        pos += 1


def _parse_fields(body: str) -> tuple[str, dict[str, str]]:
    # BibTeX format: {citation_key, field = {value}, ...}
    comma = body.find(",")
    if comma == -1:
        raise BibParseError("Missing comma after citation key")
    key = body[:comma].strip()
    if not key:
        raise BibParseError("Empty citation key")
    fields: dict[str, str] = {}
    pos = comma + 1
    while True:
        pos = _skip_delimiters(body, pos)
        if pos >= len(body):
            break
        match = FIELD_NAME.match(body, pos)
        if not match:
            raise BibParseError(f"Invalid BibTeX field near: {body[pos:pos+55]!r}")
        name = match.group().lower()
        pos = match.end()
        while pos < len(body) and body[pos].isspace():
            pos += 1
        if pos >= len(body) or body[pos] != "=":
            raise BibParseError(f"Missing '=' after field {name!r}")
        value, pos = _field_value(body, pos + 1)
        if name in fields:
            raise BibParseError(f"Duplicate field {name!r} in {key!r}")
        fields[name] = value
    return key, fields


def parse_bib_entries(path: Path) -> tuple[list[tuple[str, str, dict[str, str]]], list[str]]:
    """Read valid BibTeX entries; separately report malformed entry errors.

    One broken entry is skipped rather than discarding all valid entries in the file.
    """
    content = path.read_text(encoding="utf-8-sig", errors="replace")
    consumed_until = 0
    entries: list[tuple[str, str, dict[str, str]]] = []
    errors: list[str] = []
    for match in ENTRY_START.finditer(content):
        if match.start() < consumed_until:
            continue
        kind = match.group(1).lower()
        opener = match.group(2)
        try:
            body, consumed_until = _group(content, match.end() - 1, opener)
            if kind in IGNORE_TYPES:
                continue
            key, fields = _parse_fields(body)
            entries.append((kind, key, fields))
        except BibParseError as exc:
            line = content.count("\n", 0, match.start()) + 1
            errors.append(f"line {line}: {exc}")
    return entries, errors


def _split_authors(value: str) -> list[str]:
    """Split 'and' at brace level zero, preserving {Group and Name}."""
    authors: list[str] = []
    depth, start, i = 0, 0, 0
    while i < len(value):
        if value[i] == "\\":
            i += 2
            continue
        if value[i] == "{":
            depth += 1
        elif value[i] == "}":
            depth = max(0, depth - 1)
        if depth == 0 and value[i:i+3].lower() == "and":
            before_ok = i == 0 or value[i-1].isspace()
            after_ok = i + 3 == len(value) or value[i+3].isspace()
            if before_ok and after_ok:
                author = value[start:i].strip()
                if author:
                    authors.append(_strip_outer_braces(author))
                i += 3
                start = i
                continue
        i += 1
    last = value[start:].strip()
    if last:
        authors.append(_strip_outer_braces(last))
    return authors


def _strip_outer_braces(value: str) -> str:
    if value.startswith("{") and value.endswith("}"):
        try:
            inner, end = _group(value, 0)
            if end == len(value):
                return inner.strip()
        except BibParseError:
            pass
    return value


def _year(value: str) -> int | None:
    value = value.strip()
    return int(value) if re.fullmatch(r"\d{4}", value) else None


def _arxiv_id(folder: str, fmt: str) -> str:
    if fmt == "dotted":
        return re.sub(r"^(\d{4})-(\d{4,5})(.*)$", r"\1.\2\3", folder)
    return folder


def aggregate(root: Path, output: Path, id_format: str, issues_path: Path | None = None) -> dict:
    if not root.is_dir():
        raise FileNotFoundError(f"Input reference_output folder not found: {root}")
    # [SỬA] Duyệt paper trong cả hai nhóm, đồng thời đọc được output cũ.
    paper_dirs = sorted(iter_paper_output_dirs(root), key=lambda path: path.name)
    if not paper_dirs:
        raise ValueError(f"No paper directories found in: {root}")
    output.parent.mkdir(parents=True, exist_ok=True)
    issues: list[dict[str, str]] = []
    stats: Counter = Counter()
    seen_paper_ids: set[str] = set()
    temp_path = output.with_name(output.name + ".tmp")
    try:
        with temp_path.open("w", encoding="utf-8", newline="\n") as destination:
            for idx, paper_dir in enumerate(paper_dirs, start=1):
                stats["papers_scanned"] += 1
                paper_id = _arxiv_id(paper_dir.name, id_format)
                if paper_id in seen_paper_ids:
                    issues.append({"paper": paper_dir.name, "file": "", "code": "DUPLICATE_PAPER_ID", "detail": paper_id})
                    stats["papers_failed"] += 1
                    continue
                seen_paper_ids.add(paper_id)
                bib = paper_dir / "references.bib"
                if not bib.is_file():
                    issues.append({"paper": paper_dir.name, "file": str(bib), "code": "MISSING_BIB", "detail": "references.bib not found"})
                    stats["papers_without_bib"] += 1
                    continue
                try:
                    entries, entry_errors = parse_bib_entries(bib)
                except (OSError, UnicodeError) as exc:
                    issues.append({"paper": paper_dir.name, "file": str(bib), "code": "BIB_READ_FAILED", "detail": str(exc)})
                    stats["papers_failed"] += 1
                    continue
                for err in entry_errors:
                    issues.append({"paper": paper_dir.name, "file": str(bib), "code": "BIB_ENTRY_PARSE_FAILED", "detail": err})
                stats["entries_skipped_invalid"] += len(entry_errors)
                if not entries:
                    issues.append({"paper": paper_dir.name, "file": str(bib), "code": "EMPTY_BIB", "detail": "0 entries extracted"})
                    stats["papers_empty_bib"] += 1
                    continue
                keys: set[str] = set()
                if len(entries) != len({key for _, key, _ in entries}):
                    issues.append({"paper": paper_dir.name, "file": str(bib), "code": "DUPLICATE_CITATION_KEY", "detail": "File contains repeated keys; this paper was skipped"})
                    stats["papers_failed"] += 1
                    continue
                for entry_type, key, fields in entries:
                    if key in keys:
                        continue
                    keys.add(key)
                    authors = _split_authors(fields.get("author", ""))
                    yr_raw = fields.get("year", "")
                    yr = _year(yr_raw)
                    if yr_raw and yr is None:
                        issues.append({"paper": paper_dir.name, "file": str(bib), "code": "INVALID_YEAR", "detail": f"{key}: {yr_raw!r} -> null"})
                    if not fields.get("title", ""):
                        issues.append({"paper": paper_dir.name, "file": str(bib), "code": "MISSING_TITLE", "detail": key})
                    record = {
                        "arxiv_id": paper_id,
                        "citation_key": key,
                        "entry_type": entry_type,
                        "title": fields.get("title", ""),
                        "authors": authors,
                        "year": yr,
                        "doi": fields.get("doi", ""),
                        "journal": fields.get("journal", ""),
                        "url": fields.get("url", ""),
                    }
                    # One JSON object per line, strict schema and UTF-8.
                    destination.write(json.dumps(record, ensure_ascii=False) + "\n")
                    stats["references_exported"] += 1
                stats["papers_exported"] += 1
                if idx % 1000 == 0:
                    print(f"[PROGRESS] {idx}/{len(paper_dirs)} papers, {stats['references_exported']} entries", flush=True)
        temp_path.replace(output)  # Avoid exposing a partially written final file.
    finally:
        if temp_path.exists():
            temp_path.unlink()
    if issues_path:
        issues_path.parent.mkdir(parents=True, exist_ok=True)
        with issues_path.open("w", encoding="utf-8") as f:
            json.dump(issues, f, indent=2, ensure_ascii=False)
    print("\n[COMPLETED]", output)
    print("Papers scanned:", stats["papers_scanned"])
    print("Papers exported:", stats["papers_exported"])
    print("References exported:", stats["references_exported"])
    print("Missing .bib:", stats["papers_without_bib"])
    print("Empty .bib:", stats["papers_empty_bib"])
    print("Failed papers:", stats["papers_failed"])
    print("Malformed entries skipped:", stats["entries_skipped_invalid"])
    print("Audit warnings:", len(issues))
    if issues:
        for issue in issues[:10]:
            print(f"  [{issue['code']}] {issue['paper']}: {issue['detail']}")
        if len(issues) > 10:
            print(f"  ... and {len(issues) - 10} additional messages (use --issues-json)")
    return dict(stats)


def main() -> None:
    parser = argparse.ArgumentParser(description="Combine per-paper references.bib to one 9-column JSONL dataset")
    parser.add_argument("--root", type=Path, default=Path("reference_output"), help="Reference output root or an individual paper group")
    parser.add_argument("--output", type=Path, default=Path("bibtex.jsonl"), help="Result JSONL path")
    parser.add_argument("--id-format", choices=["folder", "dotted"], default="folder", help="Preserve folder ID or convert 2511-11709 to 2511.11709")
    parser.add_argument("--issues-json", type=Path, default=None, help="Optional diagnostic JSON (no file unless requested)")
    args = parser.parse_args()
    try:
        aggregate(args.root, args.output, args.id_format, args.issues_json)
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
