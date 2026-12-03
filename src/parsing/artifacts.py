"""Read and verify the raw outline handoff, without interpreting or cleaning TeX."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import os
import sys
import tempfile
import time
from datetime import datetime, timezone

from .models import SCHEMA_VERSION, STAGE, decode_source_bytes
from .outline import HEADING_LEVELS


STATUSES = ("ok", "empty", "partial", "failed")
ATOMIC_REPLACE_RETRY_DELAYS = (0.1, 0.2, 0.4, 0.8, 1.6, 2.0)
SUMMARY_RETRY_INTERVAL_SECONDS = 30.0


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _within(path: Path, directory: Path) -> bool:
    return path == directory or directory in path.parents


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _code_signature() -> str:
    digest = hashlib.sha256(str(SCHEMA_VERSION).encode("ascii"))
    for path in sorted(Path(__file__).parent.glob("*.py")):
        digest.update(path.name.encode("utf-8") + b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _tex_paths(version_dir: Path) -> set[str]:
    base = version_dir.resolve()
    paths = set()
    for directory, subdirs, files in os.walk(base, followlinks=False):
        subdirs[:] = sorted(d for d in subdirs if not Path(directory, d).is_symlink())
        for name in files:
            if Path(name).suffix.lower() == ".tex":
                paths.add(Path(directory, name).relative_to(base).as_posix())
    return paths


def _source_manifest(version_dir: Path, dependencies: list[str], *,
                     tex_paths: set[str] | None = None) -> list[list[str]]:
    """Hash source candidates and recorded dependencies, never dereference escapes."""
    base = version_dir.resolve()
    paths = set(dependencies) | (_tex_paths(version_dir) if tex_paths is None else tex_paths)
    manifest = []
    for relative in sorted(paths):
        candidate = base / relative
        if Path(relative).is_absolute() or not _within(candidate.resolve(), base):
            state = "outside_version"
        else:
            try:
                state = _hash_file(candidate)
            except FileNotFoundError:
                state = "missing"
            except OSError as exc:
                state = f"unreadable:{type(exc).__name__}:{exc.errno}"
        manifest.append([relative, state])
    return manifest


def _fingerprint(version_dir: Path, dependencies: list[str], code: str, *,
                 manifest: list[list[str]] | None = None) -> str:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "stage": STAGE,
        "code": code,
        "path_base": "root_directory",
        "sources": _source_manifest(version_dir, dependencies) if manifest is None else manifest,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _replace_with_retry(source: str, destination: Path) -> None:
    """Retry Windows access/sharing failures without changing the destination."""
    for attempt in range(len(ATOMIC_REPLACE_RETRY_DELAYS) + 1):
        try:
            os.replace(source, destination)
            return
        except OSError as exc:
            if (getattr(exc, "winerror", None) not in {5, 32, 33}
                    or attempt == len(ATOMIC_REPLACE_RETRY_DELAYS)):
                raise
            time.sleep(ATOMIC_REPLACE_RETRY_DELAYS[attempt])


def _write_atomic(path: Path, payload: bytes) -> None:
    """Replace one artifact; temporary file lives on the destination filesystem."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        _replace_with_retry(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        except OSError as exc:
            # Preserve the original write/replace error, including its traceback.
            print(f"Cannot remove temporary file {temporary}: {exc}", file=sys.stderr)


def _json_bytes(record: dict) -> bytes:
    return (json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _span(value, size: int) -> bool:
    return (
        isinstance(value, list) and len(value) == 2
        and all(type(x) is int for x in value)
        and 0 <= value[0] <= value[1] <= size
    )


def _validate_record(record: dict, text: str) -> bool:
    """Check saved structure before accepting a checkpoint as complete."""
    required_lists = ("nodes", "body_segments", "source_map", "bibliography_regions", "diagnostics", "compilation_path")
    if not all(isinstance(record.get(key), list) for key in required_lists):
        return False
    if not all(isinstance(item, dict) for key in required_lists for item in record[key]):
        return False
    if not isinstance(record.get("metrics"), dict):
        return False
    if record.get("root_file") is not None and not isinstance(record["root_file"], str):
        return False
    for diagnostic in record["diagnostics"]:
        if (not isinstance(diagnostic.get("code"), str)
                or not isinstance(diagnostic.get("message"), str)
                or type(diagnostic.get("affects_completeness")) is not bool):
            return False
    size = len(text)
    nodes = record["nodes"]
    if record["status"] == "empty":
        return not text and not nodes and all(not record[k] for k in ("body_segments", "source_map", "bibliography_regions")) and record.get("root_node_id") is None
    if record["status"] == "ok":
        if not nodes or nodes[0].get("kind") != "document" or nodes[0].get("parent_id") is not None:
            return False
        if record.get("root_node_id") != nodes[0].get("node_id"):
            return False
    seen = set()
    try:
        for order, node in enumerate(nodes):
            identity = node["node_id"]
            if not isinstance(identity, str) or identity in seen or node["order"] != order:
                return False
            if node["kind"] not in ("document", "heading") or not _span(node["span"], size):
                return False
            if order and (node["kind"] != "heading" or node["parent_id"] not in seen):
                return False
            seen.add(identity)
        last = 0
        for item in record["source_map"]:
            start, end = item["merged_span"]
            if not _span(item["merged_span"], size) or start != last or end <= start:
                return False
            origin = item["source_span"]
            if not _span(origin, sys.maxsize) or origin[1] - origin[0] != end - start:
                return False
            last = end
        if last != size:
            return False
        excluded = [n["span"] for n in nodes if n["kind"] == "heading"]
        previous_region_end = 0
        for region in record["bibliography_regions"]:
            region_span = region["span"]
            if not _span(region_span, size) or region_span[0] < previous_region_end:
                return False
            previous_region_end = region_span[1]
            excluded.append(region_span)
        last = 0
        for segment in record["body_segments"]:
            start, end = segment["span"]
            if not _span(segment["span"], size) or start < last or segment["parent_id"] not in seen:
                return False
            if any(start < hi and lo < end for lo, hi in excluded):
                return False
            last = end
        if record["status"] == "ok" and any(d.get("affects_completeness") for d in record["diagnostics"]):
            return False
    except (KeyError, TypeError, ValueError, AttributeError):
        return False
    return True


def _reuse(version_dir: Path, destination: Path, code: str, publication: str, version: int) -> dict | None:
    try:
        record = json.loads((destination / "outline.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, UnicodeError):
        return None
    if not isinstance(record, dict):
        return None
    if (record.get("schema_version") != SCHEMA_VERSION or record.get("stage") != STAGE
            or record.get("publication_key") != publication or record.get("version") != version
            or record.get("status") not in ("ok", "empty")):
        return None
    dependencies = record.get("dependencies")
    if not isinstance(dependencies, list) or not all(isinstance(d, str) for d in dependencies):
        return None
    if record.get("input_fingerprint") != _fingerprint(version_dir, dependencies, code):
        return None
    try:
        raw = (destination / "merged.tex").read_bytes()
        text = raw.decode("utf-8")
    except (FileNotFoundError, UnicodeError):
        return None
    if hashlib.sha256(raw).hexdigest() != record.get("merged_sha256") or "\r" in text:
        return None
    return record if _validate_record(record, text) else None



def _relative(value) -> bool:
    return (isinstance(value, str) and bool(value) and "\\" not in value
            and not PurePosixPath(value).is_absolute() and ":" not in value
            and ".." not in PurePosixPath(value).parts)


def load_outline(directory: Path, *, source_dir: Path | None = None) -> tuple[dict, str]:
    """Load an artifact pair; raise ValueError/OSError for corrupt or inconsistent output.

    With source_dir, also verify every stored source hash and mapped substring.
    Partial/failed are valid quality statuses, not validation failures.
    """
    directory = Path(directory)
    record = json.loads((directory / "outline.json").read_text(encoding="utf-8"))
    raw = (directory / "merged.tex").read_bytes()
    text = raw.decode("utf-8")
    if not isinstance(record, dict):
        raise ValueError("outline must be a JSON object")
    if (record.get("schema_version") != SCHEMA_VERSION or record.get("stage") != STAGE
            or record.get("status") not in STATUSES
            or not isinstance(record.get("publication_key"), str)
            or type(record.get("version")) is not int or record["version"] <= 0):
        raise ValueError("invalid schema, stage, identity or status")
    if raw.startswith(b"\xef\xbb\xbf") or "\r" in text:
        raise ValueError("merged.tex must be UTF-8 without BOM, with LF newlines")
    if hashlib.sha256(raw).hexdigest() != record.get("merged_sha256"):
        raise ValueError("merged SHA-256 mismatch")
    if not re.fullmatch(r"[0-9a-f]{64}", record.get("input_fingerprint", "")):
        raise ValueError("missing/invalid input fingerprint")
    if not _validate_record(record, text):
        raise ValueError("invalid outline tree, spans, diagnostics or source map")
    dependencies = record.get("dependencies")
    hashes = record.get("source_hashes", {})
    if (not isinstance(dependencies, list) or not all(_relative(p) for p in dependencies)
            or not isinstance(hashes, dict)
            or not all(_relative(p) and isinstance(h, str) and re.fullmatch(r"[0-9a-f]{64}", h)
                       for p, h in hashes.items())):
        raise ValueError("invalid dependencies/source hashes")
    nodes = record["nodes"]
    if record["status"] in {"ok", "partial"} and not nodes:
        raise ValueError("ok/partial record must contain a document")
    if record["status"] in {"empty", "failed"} and (nodes or record["body_segments"] or record.get("root_node_id")):
        raise ValueError("empty/failed record must not contain a tree")
    prefix = f"{record['publication_key']}@v{record['version']}#"
    by_id = {n["node_id"]: n for n in nodes}
    if nodes:
        root = nodes[0]
        if (root.get("kind") != "document" or root.get("parent_id") is not None
                or root["node_id"] != prefix + "document"
                or record["root_node_id"] != root["node_id"]):
            raise ValueError("invalid document root")
        previous_end = root["span"][0]
        for order, node in enumerate(nodes[1:], 1):
            parent = by_id[node["parent_id"]]
            command = node.get("heading_command")
            if (node["node_id"] != prefix + f"h{order:06d}"
                    or command not in HEADING_LEVELS or node.get("level") != HEADING_LEVELS[command]
                    or not isinstance(node.get("title_raw"), str)
                    or (node.get("short_title_raw") is not None and not isinstance(node["short_title_raw"], str))
                    or type(node.get("starred")) is not bool or type(node.get("appendix")) is not bool
                    or node["span"][0] < previous_end or node["span"][1] > root["span"][1]
                    or (parent["kind"] == "heading" and parent["level"] >= node["level"])):
                raise ValueError("invalid heading identity, level or order")
            previous_end = node["span"][1]
        for segment in record["body_segments"]:
            start, end = segment["span"]
            parent = by_id[segment["parent_id"]]
            if (not root["span"][0] <= start < end <= root["span"][1]
                    or (parent["kind"] == "heading" and start < parent["span"][1])):
                raise ValueError("body segment outside document/parent")
    instances = {}
    for instance in record["compilation_path"]:
        identity = instance.get("file_instance_id")
        if (not isinstance(identity, str) or identity in instances
                or not _relative(instance.get("source_file"))
                or (instances and instance.get("parent_instance_id") not in instances)
                or (not instances and instance.get("parent_instance_id") is not None)):
            raise ValueError("invalid compilation path")
        instances[identity] = instance
    source_texts = {}
    if source_dir is not None:
        source_dir = Path(source_dir).resolve()
        for name, digest in hashes.items():
            path = (source_dir / name).resolve()
            if source_dir not in path.parents:
                raise ValueError("source path escapes version directory")
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"source hash mismatch: {name}")
            try:
                source_texts[name], _ = decode_source_bytes(data)
            except UnicodeDecodeError:
                # An unreadable source can be recorded with an explicit diagnostic.
                pass
    for mapping in record["source_map"]:
        instance = instances.get(mapping.get("file_instance_id"))
        name = mapping.get("source_file")
        if instance is None or instance["source_file"] != name:
            raise ValueError("source map refers to an unknown file instance")
        if source_dir is not None:
            if name not in source_texts:
                raise ValueError(f"mapped source not present in source_hashes: {name}")
            lo, hi = mapping["source_span"]
            start, end = mapping["merged_span"]
            if source_texts[name][lo:hi] != text[start:end]:
                raise ValueError(f"source map content mismatch: {name}")
    return record, text


def get_body(record: dict, merged: str, node_id: str) -> str:
    """Return direct raw body segments for one document/heading, in source order."""
    if not any(n["node_id"] == node_id for n in record["nodes"]):
        raise ValueError(f"Unknown node: {node_id}")
    return "".join(merged[s["span"][0]:s["span"][1]]
                   for s in record["body_segments"] if s["parent_id"] == node_id)


def output_directories(output_dir: Path):
    """Yield all version directories, including incomplete artifact pairs."""
    for publication in sorted(Path(output_dir).iterdir()):
        if publication.is_dir() and not publication.is_symlink():
            for directory in sorted(publication.iterdir()):
                if re.fullmatch(r"v[1-9][0-9]*", directory.name) and directory.is_dir() and not directory.is_symlink():
                    yield publication.name, int(directory.name[1:]), directory


def load_empty_publication(path: Path) -> dict:
    record = json.loads(Path(path).read_text(encoding="utf-8"))
    if (not isinstance(record, dict) or record.get("schema_version") != SCHEMA_VERSION
            or record.get("stage") != STAGE or record.get("scope") != "publication"
            or record.get("publication_key") != Path(path).parent.name
            or record.get("version") is not None or record.get("status") != "empty"
            or record.get("reason") != "no_version_directories" or record.get("versions") != []
            or record.get("nodes") != [] or record.get("body_segments") != []
            or record.get("root_node_id") is not None):
        raise ValueError("invalid empty publication record")
    return record
