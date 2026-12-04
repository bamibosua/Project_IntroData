"""Append-only spool storage and publication size weighting for M2 parallel runs."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil

SPOOL_FLUSH_EVERY = 20
TABLES = ("elements", "hierarchy", "coverage", "bibtex", "reference_errors")


class _Spool:
    """Append-only store of finished publications: raw bytes per table plus an index of (offset, length).

    Used as the resume checkpoint, and to write the final tables in sorted publication order even though
    publications finish in any order.
    """

    def __init__(self, directory: Path, restart: bool) -> None:
        self.dir = directory
        if restart:
            shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True, exist_ok=True)
        self.index: dict[str, dict] = {}
        self.size = {t: (directory / f"{t}.bin").stat().st_size if (directory / f"{t}.bin").exists() else 0
                     for t in TABLES}
        index_path = directory / "index.jsonl"
        if index_path.exists():
            for line in index_path.read_text(encoding="utf-8").splitlines():
                try:
                    record = json.loads(line)
                except ValueError:
                    break  # a half-written last line
                if all(off + length <= self.size[t] for t, (off, length) in record["offsets"].items()):
                    self.index[record["key"]] = record
                else:
                    break
        # Drop bytes of a publication whose index line was never written.
        for t in TABLES:
            end = max((off + length for r in self.index.values() for tt, (off, length) in r["offsets"].items()
                       if tt == t), default=0)
            if end < self.size[t]:
                with (directory / f"{t}.bin").open("r+b") as handle:
                    handle.truncate(end)
                self.size[t] = end
        with index_path.open("w", encoding="utf-8") as handle:  # rewrite only the valid records
            for record in self.index.values():
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.files = {t: (directory / f"{t}.bin").open("ab") for t in TABLES}
        self.index_file = index_path.open("a", encoding="utf-8")
        self._pending_flushes = 0

    def flush(self) -> None:
        for handle in (*self.files.values(), self.index_file):
            handle.flush()
        self._pending_flushes = 0

    def add(self, key: str, chunks: dict[str, bytes], meta: dict) -> None:
        offsets = {}
        for table in TABLES:
            data = chunks.get(table, b"")
            offsets[table] = [self.size[table], len(data)]
            if data:
                self.files[table].write(data)
                self.size[table] += len(data)
        record = {"key": key, "offsets": offsets, **meta}
        self.index[key] = record
        self.index_file.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._pending_flushes += 1
        if self._pending_flushes >= SPOOL_FLUSH_EVERY:
            self.flush()

    def assemble(self, keys: list[str], table: str, destination: Path) -> None:
        """Copy the rows of `keys` (already sorted) into `destination`, atomically."""
        self.flush()
        tmp = destination.with_name(destination.name + ".tmp")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tmp.open("wb") as out, (self.dir / f"{table}.bin").open("rb") as source:
            for key in keys:
                offset, length = self.index[key]["offsets"].get(table, (0, 0))
                if not length:
                    continue
                source.seek(offset)
                remaining = length
                while remaining:
                    block = source.read(min(remaining, 1 << 20))
                    if not block:
                        raise OSError(f"Spool truncated while reading {key}")
                    out.write(block)
                    remaining -= len(block)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, destination)

    def close(self) -> None:
        for handle in (*self.files.values(), self.index_file):
            handle.close()


def _rows(rows: list[dict]) -> bytes:
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8")


def _publication_weight(path: Path) -> int:
    """Total bytes below a publication folder: the bigger the source, the earlier it is scheduled."""
    total, stack = 0, [path]
    while stack:
        try:
            with os.scandir(stack.pop()) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
                    else:
                        try:
                            total += entry.stat(follow_symlinks=False).st_size
                        except OSError:
                            pass
        except OSError:
            pass
    return total

