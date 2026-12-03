"""Remove old snapshots beyond the configured retention."""

from __future__ import annotations

from pathlib import Path

from linkbackup import store


def prune(target: Path, keep: int, *, dry_run: bool = False) -> list[Path]:
    """Remove the oldest complete snapshots, keeping the newest `keep`.

    Returns the removed (or, with dry_run, would-be removed) snapshots, oldest
    first. Incomplete snapshots are neither counted nor touched.
    """
    snapshots = store.list_snapshots(target)
    doomed = snapshots[: max(len(snapshots) - keep, 0)]
    if not dry_run:
        for snapshot in doomed:
            store.remove_snapshot(target, snapshot)
    return doomed
