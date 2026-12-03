from __future__ import annotations

import os
import stat
from datetime import datetime

import pytest

from conftest import write_file
from linkbackup.restore import RestoreError, resolve_snapshot, restore_snapshot
from linkbackup.snapshot import run_backup

T0 = datetime(2026, 12, 3, 18, 0, 0)


def _snapshot(cfg, now=T0):
    return run_backup(cfg, now=now).snapshot


def test_restore_all_byte_identical(make_config, tmp_path):
    cfg = make_config()
    (tmp_path / "src" / "docs" / "empty").mkdir()
    snap = _snapshot(cfg)
    dest = tmp_path / "out"
    count = restore_snapshot(cfg.target, snap.name, dest)
    assert count == 4
    for rel in ("docs/a.txt", "docs/sub/b.txt", "code/main.py", "code/README.md"):
        assert (dest / rel).read_bytes() == (tmp_path / "src" / rel).read_bytes()
    assert (dest / "docs" / "empty").is_dir()
    assert not (dest / "manifest.json").exists()


def test_restore_single_source(make_config, tmp_path):
    cfg = make_config()
    snap = _snapshot(cfg)
    dest = tmp_path / "out"
    count = restore_snapshot(cfg.target, snap.name, dest, source="docs")
    assert count == 2
    assert (dest / "a.txt").read_text(encoding="utf-8") == "alpha\n"
    assert (dest / "sub" / "b.txt").exists()
    assert not (dest / "docs").exists()
    assert not (dest / "code").exists()


def test_restore_latest_alias(make_config, tmp_path):
    cfg = make_config()
    _snapshot(cfg)
    write_file(tmp_path / "src" / "docs" / "a.txt", "changed\n")
    newest = _snapshot(cfg, datetime(2026, 12, 4, 18, 0, 0))
    assert resolve_snapshot(cfg.target, "latest") == newest
    dest = tmp_path / "out"
    restore_snapshot(cfg.target, "latest", dest, source="docs")
    assert (dest / "a.txt").read_text(encoding="utf-8") == "changed\n"


def test_restore_files_are_writable(make_config, tmp_path):
    cfg = make_config()
    snap = _snapshot(cfg)
    dest = tmp_path / "out"
    restore_snapshot(cfg.target, snap.name, dest)
    assert os.stat(dest / "docs" / "a.txt").st_mode & stat.S_IWRITE
    # snapshot stays protected
    assert not os.stat(snap / "docs" / "a.txt").st_mode & stat.S_IWRITE


def test_restore_refuses_overwrite(make_config, tmp_path):
    cfg = make_config()
    snap = _snapshot(cfg)
    dest = tmp_path / "out"
    write_file(dest / "docs" / "a.txt", "mine\n")
    with pytest.raises(RestoreError) as info:
        restore_snapshot(cfg.target, snap.name, dest)
    assert "a.txt" in str(info.value)
    assert "1" in str(info.value)
    assert (dest / "docs" / "a.txt").read_text(encoding="utf-8") == "mine\n"
    # nothing else was written
    assert not (dest / "code").exists()
    assert not (dest / "docs" / "sub").exists()


def test_restore_force_overwrites(make_config, tmp_path):
    cfg = make_config()
    snap = _snapshot(cfg)
    dest = tmp_path / "out"
    existing = write_file(dest / "docs" / "a.txt", "mine\n")
    os.chmod(existing, stat.S_IREAD)
    count = restore_snapshot(cfg.target, snap.name, dest, force=True)
    assert count == 4
    assert existing.read_text(encoding="utf-8") == "alpha\n"


def test_restore_unknown_snapshot(make_config, tmp_path):
    cfg = make_config()
    snap = _snapshot(cfg)
    with pytest.raises(RestoreError) as info:
        restore_snapshot(cfg.target, "1999-01-01_00-00-00", tmp_path / "out")
    assert snap.name in str(info.value)


def test_restore_no_snapshots(tmp_path):
    with pytest.raises(RestoreError) as info:
        resolve_snapshot(tmp_path / "target", "latest")
    assert "no snapshots" in str(info.value).lower()


def test_restore_unknown_source(make_config, tmp_path):
    cfg = make_config()
    snap = _snapshot(cfg)
    with pytest.raises(RestoreError) as info:
        restore_snapshot(cfg.target, snap.name, tmp_path / "out", source="nope")
    assert "docs" in str(info.value) and "code" in str(info.value)
    assert not (tmp_path / "out").exists()


def test_restore_umlauts(make_config, tmp_path):
    cfg = make_config()
    write_file(tmp_path / "src" / "docs" / "Übersicht größe.txt", "Grüße\n")
    snap = _snapshot(cfg)
    dest = tmp_path / "out"
    restore_snapshot(cfg.target, snap.name, dest, source="docs")
    assert (dest / "Übersicht größe.txt").read_text(encoding="utf-8") == "Grüße\n"


def test_restore_fails_on_unreadable_snapshot_folder(make_config, tmp_path, monkeypatch):
    import errno
    from pathlib import Path

    cfg = make_config()
    snap = _snapshot(cfg)
    real = os.scandir

    def scandir(path="."):
        if Path(path) == snap / "docs" / "sub":
            raise PermissionError(errno.EACCES, "denied", str(path))
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    dest = tmp_path / "out"
    with pytest.raises(RestoreError, match="sub"):
        restore_snapshot(cfg.target, snap.name, dest)
    assert not dest.exists()


def test_restore_fails_when_manifest_file_missing(make_config, tmp_path):
    cfg = make_config()
    snap = _snapshot(cfg)
    victim = snap / "docs" / "sub" / "b.txt"
    os.chmod(victim, stat.S_IWRITE | stat.S_IREAD)
    victim.unlink()
    dest = tmp_path / "out"
    with pytest.raises(RestoreError, match="docs/sub/b.txt"):
        restore_snapshot(cfg.target, snap.name, dest)
    assert not dest.exists()


@pytest.mark.parametrize("inside", ["", "restored", "nested/deeper"])
def test_restore_into_target_is_refused(make_config, inside):
    cfg = make_config()
    snap = _snapshot(cfg)
    dest = cfg.target / inside if inside else cfg.target
    before = sorted(p.name for p in cfg.target.iterdir())
    with pytest.raises(RestoreError, match="inside"):
        restore_snapshot(cfg.target, snap.name, dest, force=True)
    assert sorted(p.name for p in cfg.target.iterdir()) == before
    assert not (snap / "docs" / "a.txt").stat().st_mode & stat.S_IWRITE
