"""Snapshot storage helpers: naming, manifests, locking, copying and protection."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

INCOMPLETE_SUFFIX = ".incomplete"
MANIFEST_NAME = "manifest.json"
LOCK_NAME = "linkbackup.lock"

_NAME_FORMAT = "%Y-%m-%d_%H-%M-%S"
_NAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})(?:_(\d+))?$")
_BLOCK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class FileEntry:
    size: int
    mtime_ns: int
    sha256: str


@dataclass(frozen=True)
class SnapshotInfo:
    name: str
    file_count: int
    new_bytes: int  # sum of sizes of entries that are new or differ from the previous snapshot
    error: str | None = None  # set if the manifest could not be read


class LockError(Exception):
    """Another run holds the lock on the target."""


class SourceReadError(OSError):
    """A source file could not be opened or read."""


class ManifestError(ValueError):
    """A snapshot's manifest is missing, unreadable or malformed."""


def new_snapshot_name(target: Path, now: datetime) -> str:
    base = now.strftime(_NAME_FORMAT)
    name = base
    counter = 1
    while (target / name).exists() or (target / (name + INCOMPLETE_SUFFIX)).exists():
        counter += 1
        name = f"{base}_{counter}"
    return name


def list_snapshots(target: Path) -> list[Path]:
    """Return complete snapshots (valid name and manifest present), oldest first."""
    if not target.is_dir():
        return []
    found: list[tuple[str, int, Path]] = []
    for child in target.iterdir():
        match = _NAME_RE.match(child.name)
        if match and child.is_dir() and (child / MANIFEST_NAME).is_file():
            found.append((match.group(1), int(match.group(2) or 1), child))
    found.sort(key=lambda item: (item[0], item[1]))
    return [path for _, _, path in found]


def read_manifest(snapshot: Path) -> dict[str, FileEntry]:
    """Return the manifest entries of snapshot; raise ManifestError if unusable."""
    try:
        data = json.loads((snapshot / MANIFEST_NAME).read_text(encoding="utf-8"))
        if data["format"] != 1:
            raise ValueError(f"unsupported format {data['format']!r}")
        return {key: FileEntry(**value) for key, value in data["files"].items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        detail = f"missing key {exc}" if isinstance(exc, KeyError) else str(exc)
        raise ManifestError(
            f"manifest of snapshot {snapshot.name} is unreadable: {detail}"
        ) from exc


def write_manifest(snapshot: Path, entries: dict[str, FileEntry]) -> None:
    data = {
        "format": 1,
        "files": {
            key: {"size": e.size, "mtime_ns": e.mtime_ns, "sha256": e.sha256}
            for key, e in entries.items()
        },
    }
    (snapshot / MANIFEST_NAME).write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"
    )


def supports_hardlinks(target: Path) -> bool:
    """Check whether the target filesystem supports hardlinks (leaves no files behind)."""
    token = uuid.uuid4().hex
    original = target / f".linkbackup-test-{token}"
    link = target / f".linkbackup-test-{token}.link"
    try:
        original.write_bytes(b"x")
        os.link(original, link)
        return True
    except OSError:
        return False
    finally:
        for path in (link, original):
            try:
                path.unlink()
            except OSError:
                pass


@contextmanager
def acquire_lock(target: Path) -> Iterator[None]:
    lock_path = target / LOCK_NAME
    try:
        handle = open(lock_path, "x")
    except FileExistsError:
        raise LockError(
            f"Another linkbackup run seems to be active: lock file {lock_path} exists. "
            "If no other run is active, delete the file and try again."
        ) from None
    handle.close()
    try:
        yield
    finally:
        lock_path.unlink(missing_ok=True)


def copy_with_hash(src: Path, dst: Path) -> str:
    """Copy src to dst in blocks, preserving metadata; return the sha256 hex digest."""
    digest = hashlib.sha256()
    try:
        reader = open(src, "rb")
    except OSError as exc:
        raise SourceReadError(exc.errno, f"cannot read {src}: {exc.strerror or exc}") from exc
    with reader, open(dst, "wb") as writer:
        while True:
            try:
                block = reader.read(_BLOCK_SIZE)
            except OSError as exc:
                raise SourceReadError(
                    exc.errno, f"cannot read {src}: {exc.strerror or exc}"
                ) from exc
            if not block:
                break
            digest.update(block)
            writer.write(block)
    shutil.copystat(src, dst)
    return digest.hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while block := handle.read(_BLOCK_SIZE):
            digest.update(block)
    return digest.hexdigest()


def make_readonly(path: Path) -> None:
    os.chmod(path, stat.S_IREAD)


def protect_tree(root: Path) -> None:
    """Make every file below root read-only."""
    for dirpath, _dirnames, filenames in os.walk(root):
        for filename in filenames:
            make_readonly(Path(dirpath) / filename)


def _clear_readonly_and_retry(func, path, exc) -> None:
    """rmtree error handler: retry once without the read-only flag."""
    if isinstance(exc, tuple):  # Python 3.11 onerror passes sys.exc_info()
        exc = exc[1]
    if not isinstance(exc, PermissionError):
        raise exc
    os.chmod(path, stat.S_IWRITE)
    func(path)


def remove_snapshot(target: Path, snapshot: Path) -> None:
    """Delete a snapshot (complete or .incomplete) despite write protection.

    A complete snapshot is first renamed to *.incomplete, so an interrupted
    deletion never leaves a partial snapshot that still counts as valid.
    Hardlinked files shared with other snapshots lose their read-only flag when
    deleted, so every remaining complete snapshot is protected again afterwards.
    """
    if snapshot.parent.resolve() != target.resolve():
        raise ValueError(f"{snapshot} is not a snapshot folder of {target}")
    if not snapshot.name.endswith(INCOMPLETE_SUFFIX):
        doomed = target / (snapshot.name + INCOMPLETE_SUFFIX)
        counter = 1
        while os.path.lexists(doomed):
            counter += 1
            doomed = target / f"{snapshot.name}.{counter}{INCOMPLETE_SUFFIX}"
        os.rename(snapshot, doomed)
        snapshot = doomed
    if sys.version_info >= (3, 12):
        shutil.rmtree(snapshot, onexc=_clear_readonly_and_retry)
    else:
        shutil.rmtree(snapshot, onerror=_clear_readonly_and_retry)
    for remaining in list_snapshots(target):
        protect_tree(remaining)


def describe_snapshots(target: Path) -> list[SnapshotInfo]:
    """Summarize complete snapshots, oldest first."""
    infos: list[SnapshotInfo] = []
    previous: dict[str, FileEntry] = {}
    for snapshot in list_snapshots(target):
        try:
            manifest = read_manifest(snapshot)
        except ManifestError as exc:
            infos.append(SnapshotInfo(snapshot.name, 0, 0, error=str(exc)))
            continue
        new_bytes = sum(
            entry.size for key, entry in manifest.items() if previous.get(key) != entry
        )
        infos.append(SnapshotInfo(snapshot.name, len(manifest), new_bytes))
        previous = manifest
    return infos
