from __future__ import annotations

import os
import stat
from datetime import datetime, timedelta

from conftest import write_file
from linkbackup import store
from linkbackup.prune import prune
from linkbackup.snapshot import run_backup
from linkbackup.store import describe_snapshots, list_snapshots, read_manifest

T0 = datetime(2026, 12, 3, 18, 0, 0)


def _backups(cfg, count: int) -> list:
    return [run_backup(cfg, now=T0 + timedelta(hours=i)).snapshot for i in range(count)]


def test_prune_keeps_newest_n(make_config):
    cfg = make_config()
    snaps = _backups(cfg, 5)
    removed = prune(cfg.target, 3)
    assert removed == snaps[:2]
    assert list_snapshots(cfg.target) == snaps[2:]
    assert not snaps[0].exists() and not snaps[1].exists()


def test_prune_fewer_than_keep_removes_nothing(make_config):
    cfg = make_config()
    snaps = _backups(cfg, 2)
    assert prune(cfg.target, 5) == []
    assert list_snapshots(cfg.target) == snaps


def test_prune_dry_run_removes_nothing(make_config):
    cfg = make_config()
    snaps = _backups(cfg, 4)
    removed = prune(cfg.target, 2, dry_run=True)
    assert removed == snaps[:2]
    assert list_snapshots(cfg.target) == snaps
    assert all((s / store.MANIFEST_NAME).is_file() for s in snaps)


def test_prune_ignores_incomplete(make_config):
    cfg = make_config()
    snaps = _backups(cfg, 3)
    inc = cfg.target / ("2026-12-01_00-00-00" + store.INCOMPLETE_SUFFIX)
    leftover = write_file(inc / "docs" / "a.txt", "partial")
    removed = prune(cfg.target, 2)
    assert removed == snaps[:1]
    assert leftover.exists()
    assert list_snapshots(cfg.target) == snaps[1:]


def test_remaining_files_readonly_after_prune(make_config):
    cfg = make_config()
    snaps = _backups(cfg, 3)
    # Make every file in the remaining snapshots writable, so only prune's
    # re-protection can make them read-only again.
    for snap in snaps[1:]:
        for dirpath, _dirs, files in os.walk(snap):
            for name in files:
                os.chmod(os.path.join(dirpath, name), stat.S_IWRITE | stat.S_IREAD)
    prune(cfg.target, 2)
    checked = 0
    for snap in list_snapshots(cfg.target):
        for dirpath, _dirs, files in os.walk(snap):
            for name in files:
                path = os.path.join(dirpath, name)
                assert not os.stat(path).st_mode & stat.S_IWRITE, path
                checked += 1
    assert checked > 0


def test_describe_snapshots_new_bytes(make_config):
    cfg = make_config()
    r1 = run_backup(cfg, now=T0)
    r2 = run_backup(cfg, now=T0 + timedelta(hours=1))
    docs = next(s.path for s in cfg.sources if s.name == "docs")
    write_file(docs / "a.txt", "changed", mtime=1_700_000_000)  # 7 bytes
    r3 = run_backup(cfg, now=T0 + timedelta(hours=2))
    infos = describe_snapshots(cfg.target)
    assert [i.name for i in infos] == [r.snapshot.name for r in (r1, r2, r3)]
    assert infos[0].file_count == 4
    assert infos[0].new_bytes == sum(e.size for e in read_manifest(r1.snapshot).values())
    assert infos[1].new_bytes == 0
    assert infos[2].new_bytes == 7
    assert infos[2].file_count == 4


def test_describe_snapshots_empty_target(tmp_path):
    assert describe_snapshots(tmp_path / "nothing") == []
