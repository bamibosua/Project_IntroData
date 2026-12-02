"""Extract LaTeX citation keys and resolve version-isolated TeX fallback."""
from __future__ import annotations

import json
from pathlib import Path
import re

from .papers_bib_loader import _find_papers_files
from .reference_diagnostics import merged_tex_path
from .reference_extractor import REF_HEADING_RE, THEBIBLIOGRAPHY_RE, remove_latex_comments

EXCLUDED_CITE_COMMANDS = frozenset({
    "bibcite",
    "defcitealias",
    "declarecitecommand",
    "declaremulticitecommand",
})
AUXILIARY_TEX_TOKENS = frozenset({
    "rebuttal",
    "response",
    "author_response",
    "review_response",
    "reviewer_response",
    "cover_letter",
    "coverletter",
    "letter_to_reviewers",
})
PARTIAL_MISSING_FILE_CODES = frozenset({
    "unresolved_path_macro",
    "missing_include",
    "conditional_include",
    "ambiguous_include_case",
    "source_read_error",
    "invalid_source_encoding",
})

_CITE_OR_BIBENTRY_RE = re.compile(
    r"\\(?P<cmd>bibentry|[A-Za-z]*[Cc]ite[A-Za-z]*)\*?",
)
# A common custom citation command forwards its sole argument to natbib.
_CITE_WRAPPER = re.compile(
    r"\\(?:newcommand|renewcommand|providecommand)\s*\{\\([A-Za-z]+)\}\s*\[1\]\s*"
    r"\{\s*\\([A-Za-z]*[Cc]ite[A-Za-z]*)\s*\{#1\}\s*\}",
)
_REFERENCE_INCLUDE = re.compile(r"\\(input|include|bibliography)\s*\{([^{}]+)\}")
_OPTIONAL_BRACKET_RE = re.compile(r"\s*\[[^\]]*\]")
_OPTIONAL_PAREN_RE = re.compile(r"\s*\([^)]*\)")
_BRACED_GROUP_RE = re.compile(r"\s*\{([^{}]*)\}")


def _skip_optional(pattern: re.Pattern[str], text: str, pos: int, limit: int) -> int:
    for _ in range(limit):
        m = pattern.match(text, pos)
        if not m:
            break
        pos = m.end()
    return pos


def extract_citation_keys_from_text(text: str) -> tuple[set[str], bool]:
    """Return `(cited_keys, has_nocite_all)` from LaTeX text (comments stripped)."""
    cleaned = remove_latex_comments(text)
    cited_keys: set[str] = set()
    has_nocite_all = False
    n = len(cleaned)

    aliases = {name: target.lower() for name, target in _CITE_WRAPPER.findall(cleaned)}
    commands = _CITE_OR_BIBENTRY_RE
    if aliases:
        commands = re.compile(r"\\(?P<cmd>" + "|".join(map(re.escape, aliases)) +
                              r"|bibentry|[A-Za-z]*[Cc]ite[A-Za-z]*)(?![A-Za-z])\*?")
    for m in commands.finditer(cleaned):
        cmd = m.group("cmd")
        cmd_lower = aliases.get(cmd, cmd.lower())
        if cmd_lower in EXCLUDED_CITE_COMMANDS:
            continue
        pos = m.end()
        if pos >= n:
            continue

        groups: list[str] = []
        if cmd_lower == "bibentry":
            g = _BRACED_GROUP_RE.match(cleaned, pos)
            if g:
                groups.append(g.group(1))
        elif cmd_lower.endswith("cites"):
            pos = _skip_optional(_OPTIONAL_PAREN_RE, cleaned, pos, 2)
            while pos < n:
                nxt = _skip_optional(_OPTIONAL_BRACKET_RE, cleaned, pos, 2)
                g = _BRACED_GROUP_RE.match(cleaned, nxt)
                if not g:
                    break
                groups.append(g.group(1))
                pos = g.end()
        else:
            pos = _skip_optional(_OPTIONAL_BRACKET_RE, cleaned, pos, 2)
            g = _BRACED_GROUP_RE.match(cleaned, pos)
            if g:
                groups.append(g.group(1))

        for raw_group in groups:
            for item in raw_group.split(","):
                key = item.strip()
                if not key or re.fullmatch(r"#[1-9]", key):
                    continue
                # Pandoc's citeproc prepends ref- to the bibliography key in TeX.
                if cmd_lower == "citeproc":
                    key = key.removeprefix("ref-")
                    if not key:
                        continue
                if cmd_lower == "nocite" and key == "*":
                    has_nocite_all = True
                else:
                    cited_keys.add(key)

    return cited_keys, has_nocite_all


def _is_auxiliary_tex(path: Path) -> bool:
    stem = path.stem.lower()
    if stem in AUXILIARY_TEX_TOKENS:
        return True
    parts = {part for part in re.split(r"[-_\s]+", stem) if part}
    return bool(parts & AUXILIARY_TEX_TOKENS)


def _outline_missing_source_files(version_dir: Path) -> bool:
    outline_path = version_dir / "outline.json"
    if not outline_path.is_file():
        return False
    try:
        record = json.loads(outline_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    status = record.get("status")
    if status == "failed":
        return True
    if status != "partial":
        return False
    reasons = set(record.get("status_reasons") or [])
    diag_codes = {
        d.get("code")
        for d in record.get("diagnostics", [])
        if isinstance(d, dict) and d.get("code")
    }
    return bool((reasons | diag_codes) & PARTIAL_MISSING_FILE_CODES)


def find_included_reference_files(tex: Path, papers_dir: Path, paper: str, version: str) -> list[Path]:
    """Resolve explicit bibliography includes within the version, without executing TeX."""
    text = remove_latex_comments(tex.read_text(encoding="utf-8-sig", errors="replace"))
    requests: set[Path] = set()
    for command, arguments in _REFERENCE_INCLUDE.findall(text):
        for raw in arguments.split(",") if command == "bibliography" else (arguments,):
            target = Path(raw.strip())
            if not target.name or target.anchor or ".." in target.parts:
                continue
            if not target.suffix:
                target = target.with_suffix(".bib" if command == "bibliography" else ".tex")
            if target.suffix.lower() in {".tex", ".bib", ".bbl"}:
                requests.add(target)
    sources: list[Path] = []
    by_suffix = {
        suffix: _find_papers_files(papers_dir, paper, version, suffix)
        for suffix in {target.suffix.lower() for target in requests}
    }
    for target in sorted(requests):
        parts = tuple(part.casefold() for part in target.parts)
        candidates = [file for file in by_suffix[target.suffix.lower()]
                      if tuple(part.casefold() for part in file.parts[-len(parts):]) == parts]
        if len(candidates) != 1:
            continue
        candidate = candidates[0]
        # A .bib can actually contain a rendered TeX bibliography. Probe its
        # front matter so an ordinary large .bib is still read only by the BibTeX loader.
        with candidate.open(encoding="utf-8-sig", errors="replace") as stream:
            sample = stream.read(64 * 1024)
        if (THEBIBLIOGRAPHY_RE.search(sample) or REF_HEADING_RE.search(sample)
                or re.search(r"\\begin\s*\{(?:thebibliography|CSLReferences)\}|\\datalist(?:\[|\{)", sample)):
            if candidate not in sources:
                sources.append(candidate)
    return sources


def collect_version_citation_keys(
    version_dir: Path,
    papers_dir: Path | None,
    paper: str,
    version: str,
) -> tuple[set[str], bool, bool]:
    """Collect `(cited_keys, has_nocite_all, used_fallback)` for one paper version."""
    cited_keys: set[str] = set()
    has_nocite_all = False
    tex_path = merged_tex_path(version_dir)
    has_merged_tex = tex_path.is_file()

    if has_merged_tex:
        try:
            text = tex_path.read_text(encoding="utf-8-sig", errors="replace")
            keys, nocite_all = extract_citation_keys_from_text(text)
            cited_keys.update(keys)
            has_nocite_all = has_nocite_all or nocite_all
        except OSError:
            has_merged_tex = False

    need_fallback = (
        not has_merged_tex
        or (not cited_keys and not has_nocite_all)
        or _outline_missing_source_files(version_dir)
    )
    used_fallback = False
    if need_fallback and papers_dir is not None:
        for orig_tex in _find_papers_files(papers_dir, paper, version, ".tex"):
            if _is_auxiliary_tex(orig_tex):
                continue
            try:
                orig_text = orig_tex.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            keys, nocite_all = extract_citation_keys_from_text(orig_text)
            cited_keys.update(keys)
            has_nocite_all = has_nocite_all or nocite_all
            used_fallback = True

    return cited_keys, has_nocite_all, used_fallback
