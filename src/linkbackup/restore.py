"""Restore files from a snapshot into a destination folder."""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

from linkbackup.store import MANIFEST_NAME, FileEntry, list_snapshots, read_manifest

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


def _plan(
    snapshot: Path,
    manifest: dict[str, FileEntry],
    sources: list[str],
    dest: Path,
    flat: bool,
):
    """Return (directories, [(source file, destination file)]) to create.

    Files come from the manifest, so nothing is silently skipped; folders
    (including empty ones) come from walking the snapshot.
    """

    def walk_failed(exc: OSError) -> None:
        raise RestoreError(f"Cannot read {exc.filename} in snapshot {snapshot.name}: {exc}")

    dirs: list[Path] = []
    files: list[tuple[Path, Path]] = []
    for source in sources:
        root = snapshot / source
        base = dest if flat else dest / source
        dirs.append(base)
        for dirpath, dirnames, _filenames in os.walk(root, onerror=walk_failed):
            dirnames.sort()
            rel = Path(dirpath).relative_to(root)
            for dirname in dirnames:
                dirs.append(base / rel / dirname)
        prefix = source + "/"
        for key in sorted(k for k in manifest if k.startswith(prefix)):
            src = snapshot / key
            if not src.is_file():
                raise RestoreError(
                    f"File {key} listed in the manifest is missing from snapshot "
                    f"{snapshot.name}. Nothing was restored. Run 'linkbackup verify'."
                )
            files.append((src, base.joinpath(*key[len(prefix):].split("/"))))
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
    target_dir, dest_dir = Path(target).resolve(), Path(dest).resolve()
    if dest_dir == target_dir or dest_dir.is_relative_to(target_dir):
        raise RestoreError(
            f"Cannot restore into {dest}: it is inside the backup target {target}. "
            "Choose a folder outside the target."
        )
    snapshot = resolve_snapshot(target, name)
    manifest = read_manifest(snapshot)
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

    dirs, files = _plan(snapshot, manifest, chosen, dest, flat=source is not None)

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
