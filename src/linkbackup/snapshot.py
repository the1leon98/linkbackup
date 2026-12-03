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
                if leftover.is_dir():
                    store.remove_snapshot(target, leftover)
            snapshots = store.list_snapshots(target)
            base = snapshots[-1] if snapshots else None

            name = store.new_snapshot_name(target, now)
            incomplete = target / (name + store.INCOMPLETE_SUFFIX)
            incomplete.mkdir()
            entries = _backup_sources(
                config, incomplete, base, result, full_copy=result.full_copy
            )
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
    config: Config,
    dest: Path | None,
    base: Path | None,
    result: BackupResult,
    *,
    full_copy: bool = False,
) -> dict[str, store.FileEntry]:
    """Back up all sources into dest (None = dry run).

    `base` is the newest complete snapshot. Unchanged files are hardlinked to it
    unless full_copy is set; files that cannot be read keep their version from it.
    """
    base_entries: dict[str, store.FileEntry] = {}
    if base:
        try:
            base_entries = store.read_manifest(base)
        except store.ManifestError as exc:
            _warn(result, f"{exc}; not using it as base, copying all files.")
            base = None
    entries: dict[str, store.FileEntry] = {}
    ctx = _Context(dest, base, base_entries, entries, result, full_copy)
    for source in config.sources:
        _backup_source(source, ctx)
    return entries


@dataclass
class _Context:
    dest: Path | None
    base: Path | None
    base_entries: dict[str, store.FileEntry]
    entries: dict[str, store.FileEntry]
    result: BackupResult
    full_copy: bool


def _backup_source(source: Source, ctx: _Context) -> None:
    dest, result = ctx.dest, ctx.result
    def walk_failed(exc: OSError) -> None:
        rel = Path(exc.filename).relative_to(source.path) if exc.filename else Path()
        _file_failed(ctx, "/".join((source.name, *rel.parts)), None, exc)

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
            _backup_file(path, key, dest_dir / name if dest_dir else None, ctx)


def _excluded(name: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(name, pattern) for pattern in patterns)


def _backup_file(path: Path, key: str, dest_file: Path | None, ctx: _Context) -> None:
    result = ctx.result
    try:
        st = path.stat()
    except OSError as exc:
        _file_failed(ctx, key, dest_file, exc)
        return
    old = ctx.base_entries.get(key)
    unchanged = old and old.size == st.st_size and old.mtime_ns == st.st_mtime_ns
    if ctx.base and unchanged and not ctx.full_copy:
        if dest_file is None:  # dry run
            result.linked += 1
            return
        try:
            _link(ctx.base / key, dest_file)
        except OSError as exc:
            _warn(result, f"Could not hardlink {key} to the previous snapshot ({exc}); "
                          "copying it instead.")
        else:
            ctx.entries[key] = old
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
        _file_failed(ctx, key, dest_file, exc)
        return
    ctx.entries[key] = store.FileEntry(st.st_size, st.st_mtime_ns, digest)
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


def _file_failed(ctx: _Context, key: str, dest_file: Path | None, exc: OSError) -> None:
    """Report a file that could not be backed up; keep its previous version if any."""
    ctx.result.failed.append(key)
    if dest_file is not None and _keep_previous(ctx, key, dest_file):
        _warn(ctx.result, f"Could not back up {key}: {exc} (kept the previous version)")
    else:
        _warn(ctx.result, f"Could not back up {key}: {exc}")


def _keep_previous(ctx: _Context, key: str, dest_file: Path) -> bool:
    """Carry the base snapshot's version of key into dest_file; False if impossible."""
    old = ctx.base_entries.get(key)
    if ctx.base is None or old is None:
        return False
    if ctx.full_copy:
        try:
            store.copy_with_hash(ctx.base / key, dest_file)
        except store.SourceReadError:  # base file unreadable; write errors still abort
            dest_file.unlink(missing_ok=True)
            return False
    else:
        try:
            _link(ctx.base / key, dest_file)
        except OSError:
            return False
    ctx.entries[key] = old
    return True
