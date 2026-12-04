"""Compilation root selection, metadata matching, and conditional TeX root helpers."""
from __future__ import annotations

import difflib
import json
import posixpath
import re
import unicodedata
from pathlib import Path

from .scanner import iter_commands

_SUBFILE_COMMANDS = frozenset({"subfile", "subfileinclude"})
_IMPORT_COMMANDS = frozenset({"import", "subimport", "includefrom", "subincludefrom"})
_INCLUDE_COMMANDS = frozenset({"input", "include"}) | _SUBFILE_COMMANDS | _IMPORT_COMMANDS
_PATH_COMMANDS = _INCLUDE_COMMANDS | {"includeonly", "endinput"}
_AUXILIARY_DOCUMENT_CLASSES = frozenset({"standalone", "subfiles"})
_AUXILIARY_ROOT_TOKENS = frozenset({
    "rebuttal", "response", "author_response", "review_response",
    "reviewer_response", "cover_letter", "coverletter", "letter_to_reviewers",
})
_TITLE_COMMANDS = frozenset({"title", "icmltitle", "aistatstitle", "titletop", "jtitle"})
_TITLE_FOOTNOTE_COMMANDS = frozenset({"thanks", "footnote", "footnotemark"})
_SUPPLEMENT_TITLE_PREFIXES = (
    "supplementary material", "supplementary information", "supporting information",
    "supplemental material", "appendix", "online appendix", "technical appendix",
)
_METADATA_TITLE_MIN_SCORE = 0.85
_METADATA_TITLE_MIN_MARGIN = 0.15
_LATEX_COMMENT_RE = re.compile(r"(?<!\\)%[^\n]*")
_CONDITIONAL_DOC_CLASS_RE = re.compile(r"\\documentclass\b(?:\s*\[[^\]]*\])?(?:\s*\{([^}]*)\})?")
_CONDITIONAL_BEGIN_DOC_RE = re.compile(r"\\begin\s*\{document\}")
_TEXORPDFSTRING_RE = re.compile(r"\\texorpdfstring\s*\{[^{}]*\}\s*\{([^{}]*)\}")
_LATEX_CMD_RE = re.compile(r"\\[A-Za-z@]+\*?")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def _strip_braced_commands(text: str, names: frozenset[str]) -> str:
    """Remove commands like \\thanks{...} along with their balanced arguments."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "\\":
            j = i + 1
            while j < n and (text[j].isalpha() or text[j] == "@"):
                j += 1
            if text[i + 1:j] in names:
                k = j
                while k < n and text[k].isspace():
                    k += 1
                if k < n and text[k] == "[":
                    depth = 1
                    k += 1
                    while k < n and depth > 0:
                        if text[k] == "\\":
                            k += 2
                            continue
                        if text[k] == "[":
                            depth += 1
                        elif text[k] == "]":
                            depth -= 1
                        k += 1
                    while k < n and text[k].isspace():
                        k += 1
                if k < n and text[k] == "{":
                    depth = 1
                    k += 1
                    while k < n and depth > 0:
                        if text[k] == "\\":
                            k += 2
                            continue
                        if text[k] == "{":
                            depth += 1
                        elif text[k] == "}":
                            depth -= 1
                        k += 1
                    i = k
                    continue
        out.append(text[i])
        i += 1
    return "".join(out)


def _normalize_title_text(raw: str | None) -> str:
    """Normalize a LaTeX or metadata title for deterministic lexical comparison."""
    if not isinstance(raw, str) or not raw.strip():
        return ""
    cleaned = _LATEX_COMMENT_RE.sub(" ", raw)
    cleaned = _strip_braced_commands(cleaned, _TITLE_FOOTNOTE_COMMANDS)
    cleaned = _TEXORPDFSTRING_RE.sub(r" \1 ", cleaned)
    cleaned = cleaned.replace("\\\\", " ")
    decomposed = unicodedata.normalize("NFKD", cleaned)
    cleaned = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = _LATEX_CMD_RE.sub(" ", cleaned)
    cleaned = cleaned.replace("{", " ").replace("}", " ").replace("$", " ").replace("~", " ")
    cleaned = _NON_ALNUM_RE.sub(" ", cleaned.lower())
    return " ".join(cleaned.split())


def _title_similarity(cand_norm: str, meta_norm: str) -> float:
    """Blend SequenceMatcher ratio with token Jaccard similarity."""
    if not cand_norm or not meta_norm:
        return 0.0
    if cand_norm == meta_norm:
        return 1.0
    seq = difflib.SequenceMatcher(None, cand_norm, meta_norm).ratio()
    cand_toks = set(cand_norm.split())
    meta_toks = set(meta_norm.split())
    union = cand_toks | meta_toks
    jacc = (len(cand_toks & meta_toks) / len(union)) if union else 0.0
    return 0.55 * seq + 0.45 * jacc


def _conditional_documentclass(raw_conditional: str) -> str | None:
    """Return documentclass name if an active (uncommented) \\documentclass appears inside a conditional."""
    uncommented = _LATEX_COMMENT_RE.sub("", raw_conditional)
    match = _CONDITIONAL_DOC_CLASS_RE.search(uncommented)
    if not match:
        return None
    return (match.group(1) or "").strip().casefold()


def _conditional_has_begin_document(raw_conditional: str) -> bool:
    uncommented = _LATEX_COMMENT_RE.sub("", raw_conditional)
    return bool(_CONDITIONAL_BEGIN_DOC_RE.search(uncommented))


def _within(path: Path, base: Path) -> bool:
    try:
        path.relative_to(base)
        return True
    except ValueError:
        return False


class RootSelectionMixin:
    """Root discovery and disambiguation methods mixed into ``_Gatherer``."""

    @staticmethod
    def include_key(literal: str) -> str:
        literal = literal.strip().replace("\\", "/")
        if literal.lower().endswith(".tex"):
            literal = literal[:-4]
        return str(Path(literal)).replace("\\", "/")

    @staticmethod
    def _is_auxiliary_root_name(path: Path) -> bool:
        stem = path.stem.casefold().replace("-", "_")
        if stem in _AUXILIARY_ROOT_TOKENS:
            return True
        return any(
            token in stem
            for token in ("rebuttal", "cover_letter", "coverletter", "author_response", "review_response", "reviewer_response")
        )

    def _referenced_child_roots(self, root_path: Path, remaining: set[Path]) -> set[Path]:
        text = self.cache.get(root_path, "")
        referenced: set[Path] = set()
        saved_root_dir = self.root_directory
        self.root_directory = root_path.parent
        try:
            for command in iter_commands(text, include_math=True):
                if command.name == "endinput" or (command.name == "end" and command.arg == "document"):
                    break
                if command.name in _INCLUDE_COMMANDS:
                    child, _ = self.resolve_include(command, root_path, record=False)
                    if child is not None and child in remaining and child != root_path:
                        referenced.add(child)
        finally:
            self.root_directory = saved_root_dir
        return referenced

    def _resolve_forced_root(self, rel_path: str) -> Path | None:
        normalized = posixpath.normpath(rel_path.strip().replace("\\", "/").lstrip("/"))
        if normalized in ("", ".") or normalized == ".." or normalized.startswith("../"):
            return None
        resolved = self._files_exact.get(normalized)
        if resolved is None:
            matches = self._files_casefold.get(normalized.casefold(), [])
            if len(matches) == 1:
                resolved = matches[0]
        if resolved is None or not _within(resolved, self.base) or not resolved.is_file():
            return None
        return resolved

    def _load_metadata_title(self) -> str | None:
        meta_path = self.base.parent / "metadata.json"
        if not meta_path.is_file():
            return None
        try:
            payload = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            return None
        if not isinstance(payload, dict):
            return None
        norm = _normalize_title_text(payload.get("title"))
        return norm or None

    def _extract_title_from_file(
        self,
        path: Path,
        *,
        root_dir: Path,
        visited: set[Path],
        depth: int = 0,
    ) -> str | None:
        if path in visited or depth > 2:
            return None
        visited.add(path)
        text = self.read(path, probe=True)
        if text is None:
            return None
        saved_root_dir = self.root_directory
        self.root_directory = root_dir
        try:
            for command in iter_commands(text):
                if command.name in _TITLE_COMMANDS and command.arg:
                    norm = _normalize_title_text(command.arg)
                    if norm:
                        return norm
                if command.name == "twocolumn" and command.optional:
                    for nested in iter_commands(command.optional):
                        if nested.name in _TITLE_COMMANDS and nested.arg:
                            norm = _normalize_title_text(nested.arg)
                            if norm:
                                return norm
                if command.name in _INCLUDE_COMMANDS and depth < 2:
                    child, _ = self.resolve_include(command, path, record=False)
                    if (
                        child is not None
                        and child.suffix.lower() == ".tex"
                        and _within(child, self.base)
                        and child.is_file()
                    ):
                        found = self._extract_title_from_file(
                            child, root_dir=root_dir, visited=visited, depth=depth + 1
                        )
                        if found:
                            return found
                if (
                    command.name in {"endinput", "maketitle", "section", "chapter"}
                    or (command.name == "end" and command.arg == "document")
                ):
                    break
        finally:
            self.root_directory = saved_root_dir
        return None

    def _resolve_by_metadata(
        self, remaining: list[Path]
    ) -> tuple[Path, list[Path], float, float] | None:
        meta_norm = self._load_metadata_title()
        if not meta_norm:
            return None
        scored: list[tuple[float, str, Path]] = []
        for cand in remaining:
            cand_norm = self._extract_title_from_file(cand, root_dir=cand.parent, visited=set())
            if not cand_norm:
                # Never discard a candidate whose title could not be extracted cleanly.
                return None
            scored.append((_title_similarity(cand_norm, meta_norm), cand_norm, cand))
        scored.sort(key=lambda item: (item[0], self.relative(item[2])), reverse=True)
        top1_score, top1_norm, top1_path = scored[0]
        top2_score = scored[1][0]
        others_are_supplements = (
            top1_norm == meta_norm
            and not meta_norm.startswith(_SUPPLEMENT_TITLE_PREFIXES)
            and all(norm.startswith(_SUPPLEMENT_TITLE_PREFIXES) for _, norm, _ in scored[1:])
        )
        if (
            top1_score >= _METADATA_TITLE_MIN_SCORE
            and ((top1_score - top2_score) >= _METADATA_TITLE_MIN_MARGIN or others_are_supplements)
        ):
            skipped = [p for p in remaining if p != top1_path]
            return top1_path, skipped, top1_score, top2_score
        return None

    def _find_conditional_roots(
        self, candidates: list[Path]
    ) -> tuple[list[Path], dict[Path, str]]:
        cond_roots: list[Path] = []
        cond_classes: dict[Path, str] = {}
        seen: set[Path] = set()
        for original in candidates:
            path = original.resolve()
            if path in seen or not _within(path, self.base):
                continue
            text = self.read(path, probe=True)
            if text is None:
                continue
            found_class: str | None = None
            has_begin_doc = False
            for command in iter_commands(text):
                if command.name == "begin" and command.arg == "document":
                    has_begin_doc = True
                    break
                if command.name == "__conditional__":
                    raw = command.arg or ""
                    if found_class is None:
                        found_class = _conditional_documentclass(raw)
                    if _conditional_has_begin_document(raw):
                        has_begin_doc = True
                        break
                if command.name == "endinput" or (command.name == "end" and command.arg == "document"):
                    break
            if found_class is not None and has_begin_doc:
                cond_roots.append(path)
                cond_classes[path] = found_class
                seen.add(path)
        return cond_roots, cond_classes
