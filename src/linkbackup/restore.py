"""Restore files from a snapshot into a destination folder."""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

from linkbackup.store import MANIFEST_NAME, list_snapshots

_WRITABLE = stat.S_IWRITE | stat.S_IREAD


class RestoreError(Exception):
    """A snapshot could not be resolved or restored."""


def resolve_snapshot(target: Path, name: str) -> Path:
    """Return the snapshot called `name` ("latest" = newest complete snapshot)."""
    snapshots = list_snapshots(target)
    if not snapshots:
        raise RestoreError(f"No snapshots found in {target}.")
    if name == "latest":
        return snapshots[-1]
    for snapshot in snapshots:
        if snapshot.name == name:
            return snapshot
    available = ", ".join(s.name for s in snapshots)
    raise RestoreError(f"Unknown snapshot '{name}'. Available snapshots: {available}")


def _plan(snapshot: Path, sources: list[str], dest: Path, flat: bool):
    """Return (directories, [(source file, destination file)]) to create."""
    dirs: list[Path] = []
    files: list[tuple[Path, Path]] = []
    for source in sources:
        root = snapshot / source
        base = dest if flat else dest / source
        dirs.append(base)
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames.sort()
            rel = Path(dirpath).relative_to(root)
            for dirname in dirnames:
                dirs.append(base / rel / dirname)
            for filename in sorted(filenames):
                files.append((Path(dirpath) / filename, base / rel / filename))
    return dirs, files


def restore_snapshot(
    target: Path,
    name: str,
    dest: Path,
    *,
    source: str | None = None,
    force: bool = False,
) -> int:
    """Copy snapshot content into dest; return the number of files restored.

    Without `source`, each source lands in dest/<source-name>/; with `source`,
    its content goes directly into dest. Existing files are only overwritten
    with `force`; all conflicts are detected before anything is written.
    """
    snapshot = resolve_snapshot(target, name)
    available = sorted(
        child.name
        for child in snapshot.iterdir()
        if child.is_dir() and child.name != MANIFEST_NAME
    )
    if source is not None:
        if source not in available:
            raise RestoreError(
                f"Unknown source '{source}' in snapshot {snapshot.name}. "
                f"Available sources: {', '.join(available)}"
            )
        chosen = [source]
    else:
        chosen = available

    dirs, files = _plan(snapshot, chosen, dest, flat=source is not None)

    # With force, only a directory standing where a file belongs is a conflict.
    conflicts = [d for _, d in files if os.path.lexists(d) and (not force or d.is_dir())]
    conflicts += [d for d in dirs if os.path.lexists(d) and not d.is_dir()]
    if conflicts:
        shown = ", ".join(str(p) for p in conflicts[:3])
        more = " ..." if len(conflicts) > 3 else ""
        hint = "" if force else " Use --force to overwrite existing files."
        raise RestoreError(
            f"{len(conflicts)} path(s) in {dest} already exist or conflict "
            f"(e.g. {shown}{more}). Nothing was restored.{hint}"
        )

    for directory in dirs:
        directory.mkdir(parents=True, exist_ok=True)
    for src, dst in files:
        if os.path.lexists(dst):
            os.chmod(dst, _WRITABLE)
        shutil.copy2(src, dst)
        os.chmod(dst, _WRITABLE)
    return len(files)
