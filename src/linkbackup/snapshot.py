"""Hardlink-based snapshot backup (see docs/design.md, section 5.4)."""

from __future__ import annotations

import fnmatch
import logging
import os
import stat
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from linkbackup import store
from linkbackup.config import Config, Source

log = logging.getLogger("linkbackup")


class BackupError(Exception):
    """The backup run was aborted."""


@dataclass
class BackupResult:
    snapshot: Path | None  # None for a dry run
    copied: int = 0
    linked: int = 0
    bytes_copied: int = 0
    failed: list[str] = field(default_factory=list)  # manifest keys
    warnings: list[str] = field(default_factory=list)
    full_copy: bool = False  # True if the run worked without hardlinks


def run_backup(
    config: Config, *, dry_run: bool = False, now: datetime | None = None
) -> BackupResult:
    """Create a new snapshot of all sources (or only simulate it with dry_run)."""
    now = now or datetime.now()
    target = config.target
    if dry_run:
        result = BackupResult(snapshot=None)
        base = store.list_snapshots(target)[-1:]  # empty if target is missing
        _backup_sources(config, None, base[0] if base else None, result)
        return result

    target.mkdir(exist_ok=True)
    with store.acquire_lock(target):
        result = BackupResult(snapshot=None)
        try:
            if not store.supports_hardlinks(target):
                if not config.allow_full_copy:
                    raise BackupError(
                        "The target does not support hardlinks (probably FAT32/exFAT). "
                        "Format it as NTFS or set allow_full_copy = true."
                    )
                result.full_copy = True
                _warn(result, "Target has no hardlink support: making full copies.")
            for leftover in target.glob("*" + store.INCOMPLETE_SUFFIX):
                store.remove_snapshot(target, leftover)
            snapshots = store.list_snapshots(target)
            base = None if result.full_copy or not snapshots else snapshots[-1]

            name = store.new_snapshot_name(target, now)
            incomplete = target / (name + store.INCOMPLETE_SUFFIX)
            incomplete.mkdir()
            entries = _backup_sources(config, incomplete, base, result)
            store.write_manifest(incomplete, entries)
            store.protect_tree(incomplete)
            final = target / name
            os.rename(incomplete, final)
            result.snapshot = final
        except BackupError:
            raise
        except Exception as exc:
            raise BackupError(f"Backup aborted: {exc}") from exc
    return result


def _warn(result: BackupResult, message: str) -> None:
    log.warning(message)
    result.warnings.append(message)


def _backup_sources(
    config: Config, dest: Path | None, base: Path | None, result: BackupResult
) -> dict[str, store.FileEntry]:
    base_entries = store.read_manifest(base) if base else {}
    entries: dict[str, store.FileEntry] = {}
    for source in config.sources:
        _backup_source(source, dest, base, base_entries, entries, result)
    return entries


def _backup_source(
    source: Source,
    dest: Path | None,
    base: Path | None,
    base_entries: dict[str, store.FileEntry],
    entries: dict[str, store.FileEntry],
    result: BackupResult,
) -> None:
    def walk_failed(exc: OSError) -> None:
        rel = Path(exc.filename).relative_to(source.path) if exc.filename else Path()
        _file_failed(result, "/".join((source.name, *rel.parts)), exc)

    walker = os.walk(source.path, followlinks=False, onerror=walk_failed)
    for dirpath, dirnames, filenames in walker:
        here = Path(dirpath)
        rel_dir = here.relative_to(source.path)
        dest_dir = dest / source.name / rel_dir if dest else None
        if dest_dir:
            dest_dir.mkdir(parents=True, exist_ok=True)

        kept_dirs = []
        for name in sorted(dirnames):
            if _excluded(name, source.exclude):
                continue
            if (here / name).is_symlink():
                _warn(result, f"Skipping symbolic link: {here / name}")
                continue
            kept_dirs.append(name)
        dirnames[:] = kept_dirs

        for name in sorted(filenames):
            if _excluded(name, source.exclude):
                continue
            path = here / name
            if path.is_symlink():
                _warn(result, f"Skipping symbolic link: {path}")
                continue
            key = "/".join((source.name, *rel_dir.parts, name))
            _backup_file(
                path, key, dest_dir / name if dest_dir else None,
                base, base_entries, entries, result,
            )


def _excluded(name: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(name, pattern) for pattern in patterns)


def _backup_file(
    path: Path,
    key: str,
    dest_file: Path | None,
    base: Path | None,
    base_entries: dict[str, store.FileEntry],
    entries: dict[str, store.FileEntry],
    result: BackupResult,
) -> None:
    try:
        st = path.stat()
    except OSError as exc:
        _file_failed(result, key, exc)
        return
    old = base_entries.get(key)
    if base and old and old.size == st.st_size and old.mtime_ns == st.st_mtime_ns:
        if dest_file:
            _link(base / key, dest_file)
        entries[key] = old
        result.linked += 1
        return
    if dest_file is None:  # dry run
        result.copied += 1
        result.bytes_copied += st.st_size
        return
    try:
        digest = store.copy_with_hash(path, dest_file)
    except store.SourceReadError as exc:
        dest_file.unlink(missing_ok=True)
        _file_failed(result, key, exc)
        return
    entries[key] = store.FileEntry(st.st_size, st.st_mtime_ns, digest)
    result.copied += 1
    result.bytes_copied += st.st_size


def _link(src: Path, dst: Path) -> None:
    try:
        os.link(src, dst)
    except PermissionError:
        # Windows may refuse to link read-only files: lift the flag for the retry.
        os.chmod(src, stat.S_IREAD | stat.S_IWRITE)
        try:
            os.link(src, dst)
        finally:
            store.make_readonly(src)


def _file_failed(result: BackupResult, key: str, exc: OSError) -> None:
    result.failed.append(key)
    _warn(result, f"Could not back up {key}: {exc}")
