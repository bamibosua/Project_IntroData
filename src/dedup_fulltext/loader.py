"""Read `<publication_key>/v<N>/cleaned_nodes.json` from a directory or a .zip, one publication at a time."""

from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
import re
from typing import Any, Callable, Iterable, Iterator
import zipfile

# `<publication_key>/v<N>/cleaned_nodes.json`; the key is the directory right above `v<N>` (any name, e.g. the
# arXiv `2511-11709`, or a test folder), so a zip with a leading top-level folder works as well.
PUB_VER_RE = re.compile(r"(?:^|/)([^/]+)/v(\d+)/cleaned_nodes\.json$")
CITE_MAP_RE = re.compile(r"(?:^|/)([^/]+)/cite_map\.json$")

PublicationIter = Iterator[tuple[str, list[dict[str, Any]]]]


def _index(paths: Iterable[str], limit: int | None) -> tuple[list[str], dict[str, dict[int, str]]]:
    """File names -> sorted publication keys and {pub_key: {version: name}} (first copy in sorted order wins)."""
    by_pub: dict[str, dict[int, str]] = defaultdict(dict)
    for name in sorted(paths):
        match = PUB_VER_RE.search(name.replace("\\", "/"))
        if match:
            by_pub[match.group(1)].setdefault(int(match.group(2)), name)
    keys = sorted(by_pub)
    return (keys[:limit] if limit is not None else keys), by_pub


def _load_versions(read: Callable[[str], bytes], versions: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """Parse the version documents. The version number of the PATH is authoritative (the JSON may lack it)."""
    docs = []
    for version, name in versions:
        doc = json.loads(read(name).decode("utf-8"))
        doc["version"] = version
        docs.append(doc)
    return docs


def _open_directory(root: Path, limit: int | None, skip: frozenset[str]) -> tuple[int, PublicationIter]:
    if not root.is_dir():
        raise FileNotFoundError(f"Input directory not found: {root}")
    keys, by_pub = _index((str(p.relative_to(root)) for p in root.rglob("cleaned_nodes.json")), limit)
    if not keys:
        raise FileNotFoundError(f"No <pub>/v<N>/cleaned_nodes.json found under {root}")

    def read(name: str) -> bytes:
        return (root / name).read_bytes()

    def generate() -> PublicationIter:
        for key in keys:
            if key not in skip:
                yield key, _load_versions(read, sorted(by_pub[key].items()))

    return len(keys), generate()


def _open_zip(path: Path, limit: int | None, skip: frozenset[str]) -> tuple[int, PublicationIter]:
    if not path.is_file():
        raise FileNotFoundError(f"Archive not found: {path}")
    with zipfile.ZipFile(path) as zf:
        keys, by_pub = _index(zf.namelist(), limit)
    if not keys:
        raise ValueError(f"No <pub>/v<N>/cleaned_nodes.json entries inside {path}")

    def generate() -> PublicationIter:
        with zipfile.ZipFile(path) as zf:
            for key in keys:
                if key not in skip:
                    yield key, _load_versions(zf.read, sorted(by_pub[key].items()))

    return len(keys), generate()


def open_publications(
    source: Path, limit: int | None = None, skip: Iterable[str] = ()
) -> tuple[int, PublicationIter]:
    """Return (publication count, iterator of (publication_key, [version documents sorted by version])).

    The count covers every publication; the keys in `skip` (already processed in an earlier, interrupted run)
    are not read again by the iterator.
    """
    opener: Callable[[Path, int | None, frozenset[str]], tuple[int, PublicationIter]]
    opener = _open_zip if source.is_file() and source.suffix.lower() == ".zip" else _open_directory
    return opener(source, limit, frozenset(skip))


def _clean_cite_map(raw: dict[str, Any]) -> dict[str, str]:
    """Keep only real renames (old_key != canonical_key) with string values."""
    return {str(k): v for k, v in raw.items() if isinstance(v, str) and str(k) != v}


def _extract_paper_cite_map(data: Any, pub_key: str) -> dict[str, str]:
    """Extract {old_key: canonical_key} from any supported per-paper cite_map.json layout.

    Supported layouts:
    1. Wrapped schema: {"schema_version": 1, ..., "cite_map": {"old": "new", ...}}
    2. Keyed by publication/arXiv ID: {"2511.11709": {"old": "new"}} or {"2511-11709": {...}}
    3. Direct flat mapping: {"old": "new", ...}
    """
    if not isinstance(data, dict) or not data:
        return {}
    if isinstance(data.get("cite_map"), dict):
        return _clean_cite_map(data["cite_map"])
    arxiv_id = pub_key.replace("-", ".", 1)
    for candidate in (arxiv_id, pub_key):
        if isinstance(data.get(candidate), dict):
            return _clean_cite_map(data[candidate])
    if len(data) == 1:
        only = next(iter(data.values()))
        if isinstance(only, dict):
            return _clean_cite_map(only)
    if all(isinstance(v, str) for v in data.values()):
        return _clean_cite_map(data)
    return {}


class CiteMapStore:
    """Lazy lookup of per-publication citation key maps from a directory, .zip, or single global JSON.

    Directory / .zip layouts expect `<publication_key>/cite_map.json` (with optional wrapper folders,
    e.g. `reference_output/2511-11709/cite_map.json`), reading each file on demand to keep RAM flat.
    """

    def __init__(self, source: Path | None) -> None:
        self.source = source
        self._mode = "none"
        self._global: dict[str, Any] = {}
        self._dir_root: Path | None = None
        self._dir_index: dict[str, Path] | None = None
        self._zf: zipfile.ZipFile | None = None
        self._zip_index: dict[str, str] = {}
        if source is None:
            return
        if not source.exists():
            raise FileNotFoundError(f"Cite map path not found: {source}")
        if source.is_dir():
            self._mode = "dir"
            self._dir_root = self._detect_dir_root(source)
        elif source.suffix.lower() == ".zip":
            self._mode = "zip"
            self._zf = zipfile.ZipFile(source)
            for name in sorted(self._zf.namelist()):
                match = CITE_MAP_RE.search(name.replace("\\", "/"))
                if match:
                    self._zip_index.setdefault(match.group(1), name)
        else:
            self._mode = "json"
            self._global = json.loads(source.read_text(encoding="utf-8"))

    @staticmethod
    def _detect_dir_root(root: Path) -> Path:
        """If root wraps a single subfolder (e.g. root/reference_output/<pub>/cite_map.json), unwrap it."""
        subdirs = [p for p in root.iterdir() if p.is_dir()]
        if len(subdirs) == 1 and not (subdirs[0] / "cite_map.json").is_file():
            return subdirs[0]
        return root

    def _lookup_dir_file(self, pub_key: str) -> Path | None:
        assert self._dir_root is not None
        arxiv_id = pub_key.replace("-", ".", 1)
        for name in (pub_key, arxiv_id):
            candidate = self._dir_root / name / "cite_map.json"
            if candidate.is_file():
                return candidate
        if self._dir_index is None:
            self._dir_index = {}
            for path in sorted(self._dir_root.rglob("cite_map.json")):
                self._dir_index.setdefault(path.parent.name, path)
        return self._dir_index.get(pub_key) or self._dir_index.get(arxiv_id)

    def get(self, pub_key: str) -> dict[str, str] | None:
        if self._mode == "none":
            return None
        arxiv_id = pub_key.replace("-", ".", 1)
        if self._mode == "json":
            raw = self._global.get(arxiv_id)
            if not isinstance(raw, dict):
                raw = self._global.get(pub_key)
            cleaned = _clean_cite_map(raw) if isinstance(raw, dict) else {}
            return cleaned or None
        if self._mode == "dir":
            path = self._lookup_dir_file(pub_key)
            if path is None:
                return None
            data = json.loads(path.read_text(encoding="utf-8"))
            return _extract_paper_cite_map(data, pub_key) or None
        if self._mode == "zip":
            assert self._zf is not None
            member = self._zip_index.get(pub_key) or self._zip_index.get(arxiv_id)
            if member is None:
                return None
            data = json.loads(self._zf.read(member).decode("utf-8"))
            return _extract_paper_cite_map(data, pub_key) or None
        return None

    def close(self) -> None:
        if self._zf is not None:
            self._zf.close()
            self._zf = None

    def __enter__(self) -> "CiteMapStore":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()
