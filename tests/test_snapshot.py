from __future__ import annotations

import errno
import os
import stat
from datetime import datetime
from pathlib import Path

import pytest

from conftest import write_file
from linkbackup import store
from linkbackup.snapshot import BackupError, run_backup
from linkbackup.store import LockError, SourceReadError, list_snapshots, read_manifest

T1 = datetime(2026, 12, 3, 18, 0, 0)
T2 = datetime(2026, 12, 3, 19, 0, 0)
T3 = datetime(2026, 12, 3, 20, 0, 0)

ALL_KEYS = {"docs/a.txt", "docs/sub/b.txt", "code/main.py", "code/README.md"}


def _src(cfg, name: str) -> Path:
    return next(s.path for s in cfg.sources if s.name == name)


def test_first_backup_copies_everything(make_config):
    r = run_backup(make_config(), now=T1)
    assert r.copied == 4 and r.linked == 0 and r.failed == []
    assert r.snapshot.name == "2026-12-03_18-00-00"
    assert set(read_manifest(r.snapshot)) == ALL_KEYS
    assert r.bytes_copied == sum(e.size for e in read_manifest(r.snapshot).values())
    assert r.full_copy is False


def test_unchanged_file_is_hardlinked(make_config):
    cfg = make_config()
    r1 = run_backup(cfg, now=T1)
    r2 = run_backup(cfg, now=T2)
    assert r2.linked == 4 and r2.copied == 0 and r2.bytes_copied == 0
    assert os.path.samefile(r1.snapshot / "docs/a.txt", r2.snapshot / "docs/a.txt")
    assert read_manifest(r1.snapshot) == read_manifest(r2.snapshot)


def test_changed_file_is_copied_old_version_kept(make_config):
    cfg = make_config()
    r1 = run_backup(cfg, now=T1)
    write_file(_src(cfg, "docs") / "a.txt", "changed!\n", mtime=1_000_000_000)
    r2 = run_backup(cfg, now=T2)
    assert r2.copied == 1 and r2.linked == 3
    assert (r1.snapshot / "docs/a.txt").read_text(encoding="utf-8") == "alpha\n"
    assert (r2.snapshot / "docs/a.txt").read_text(encoding="utf-8") == "changed!\n"
    assert not os.path.samefile(r1.snapshot / "docs/a.txt", r2.snapshot / "docs/a.txt")
    assert read_manifest(r2.snapshot)["docs/a.txt"].mtime_ns == 1_000_000_000 * 10**9


def test_deleted_source_file_missing_in_new_snapshot(make_config):
    cfg = make_config()
    run_backup(cfg, now=T1)
    (_src(cfg, "docs") / "a.txt").unlink()
    r2 = run_backup(cfg, now=T2)
    assert not (r2.snapshot / "docs/a.txt").exists()
    assert "docs/a.txt" not in read_manifest(r2.snapshot)


def test_empty_directories_are_kept(make_config):
    cfg = make_config()
    (_src(cfg, "docs") / "empty" / "deeper").mkdir(parents=True)
    r = run_backup(cfg, now=T1)
    assert (r.snapshot / "docs/empty/deeper").is_dir()


def test_exclude_patterns(make_config, tmp_path):
    cfg = make_config(
        sources=[
            {
                "name": "docs",
                "path": str(tmp_path / "src" / "docs"),
                "exclude": ["*.tmp", "node_modules"],
            }
        ]
    )
    docs = _src(cfg, "docs")
    write_file(docs / "scratch.tmp", "x")
    write_file(docs / "node_modules" / "pkg" / "i.js", "x")
    write_file(docs / "sub" / "deep.tmp", "x")
    r = run_backup(cfg, now=T1)
    assert set(read_manifest(r.snapshot)) == {"docs/a.txt", "docs/sub/b.txt"}
    assert not (r.snapshot / "docs/scratch.tmp").exists()
    assert not (r.snapshot / "docs/node_modules").exists()


def test_symlink_skipped_with_warning(make_config):
    cfg = make_config()
    docs = _src(cfg, "docs")
    other = docs.parent / "elsewhere"
    write_file(other / "x.txt", "x")
    try:
        os.symlink(docs / "a.txt", docs / "link.txt")
        os.symlink(other, docs / "linkdir", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not available")
    r = run_backup(cfg, now=T1)
    assert set(read_manifest(r.snapshot)) == ALL_KEYS
    assert not (r.snapshot / "docs/link.txt").exists()
    assert not (r.snapshot / "docs/linkdir").exists()
    assert any("link.txt" in w for w in r.warnings)
    assert any("linkdir" in w for w in r.warnings)


def test_snapshot_files_are_readonly(make_config):
    cfg = make_config()
    r1 = run_backup(cfg, now=T1)
    r2 = run_backup(cfg, now=T2)
    for snap in (r1.snapshot, r2.snapshot):
        mode = (snap / "docs/a.txt").stat().st_mode
        assert not mode & stat.S_IWRITE


def test_incomplete_never_used_as_base_and_removed(make_config):
    cfg = make_config()
    leftover = cfg.target / "2026-12-03_17-00-00.incomplete"
    write_file(leftover / "docs/a.txt", "alpha\n")
    r = run_backup(cfg, now=T1)
    assert r.copied == 4 and r.linked == 0
    assert not leftover.exists()


def test_dry_run_writes_nothing(make_config):
    cfg = make_config()
    r = run_backup(cfg, dry_run=True, now=T1)
    assert r.snapshot is None
    assert r.copied == 4 and r.linked == 0 and r.bytes_copied > 0
    assert not cfg.target.exists()


def test_dry_run_counts_against_base_and_leaves_target_unchanged(make_config):
    cfg = make_config()
    run_backup(cfg, now=T1)
    write_file(_src(cfg, "docs") / "a.txt", "changed!\n", mtime=1_000_000_000)
    before = sorted(p.name for p in cfg.target.iterdir())
    r = run_backup(cfg, dry_run=True, now=T2)
    assert r.copied == 1 and r.linked == 3 and r.snapshot is None
    assert sorted(p.name for p in cfg.target.iterdir()) == before


def test_no_hardlink_support_aborts(make_config, monkeypatch):
    cfg = make_config()
    monkeypatch.setattr(store, "supports_hardlinks", lambda target: False)
    with pytest.raises(BackupError) as info:
        run_backup(cfg, now=T1)
    assert "NTFS" in str(info.value) and "allow_full_copy" in str(info.value)
    assert not (cfg.target / store.LOCK_NAME).exists()


def test_no_hardlink_support_full_copy(make_config, monkeypatch):
    cfg = make_config(allow_full_copy=True)
    monkeypatch.setattr(store, "supports_hardlinks", lambda target: False)
    run_backup(cfg, now=T1)
    r = run_backup(cfg, now=T2)
    assert r.full_copy is True and r.copied == 4 and r.linked == 0
    assert r.warnings
    assert not os.path.samefile(
        list_snapshots(cfg.target)[0] / "docs/a.txt", r.snapshot / "docs/a.txt"
    )


def test_unreadable_source_file_is_reported(make_config, monkeypatch):
    cfg = make_config()
    real = store.copy_with_hash

    def flaky(src, dst):
        if Path(src).name == "a.txt":
            raise SourceReadError(errno.EACCES, "locked")
        return real(src, dst)

    monkeypatch.setattr(store, "copy_with_hash", flaky)
    r = run_backup(cfg, now=T1)
    assert r.failed == ["docs/a.txt"]
    assert r.snapshot in list_snapshots(cfg.target)
    assert set(read_manifest(r.snapshot)) == ALL_KEYS - {"docs/a.txt"}
    assert (r.snapshot / "docs/sub/b.txt").is_file()
    assert (r.snapshot / "code/main.py").is_file()
    assert (r.snapshot / "code/README.md").is_file()
    assert any("docs/a.txt" in w for w in r.warnings)


def test_target_write_error_aborts(make_config, monkeypatch):
    cfg = make_config()
    real = store.copy_with_hash
    calls = {"n": 0}

    def failing(src, dst):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError(errno.ENOSPC, "No space")
        return real(src, dst)

    monkeypatch.setattr(store, "copy_with_hash", failing)
    with pytest.raises(BackupError) as info:
        run_backup(cfg, now=T1)
    assert isinstance(info.value.__cause__, OSError)
    assert list_snapshots(cfg.target) == []
    assert list(cfg.target.glob("*.incomplete"))
    assert not (cfg.target / store.LOCK_NAME).exists()


def test_umlaut_and_space_paths(make_config):
    cfg = make_config()
    write_file(_src(cfg, "docs") / "Prüfung Übersicht.docx", "inhalt")
    r = run_backup(cfg, now=T1)
    assert "docs/Prüfung Übersicht.docx" in read_manifest(r.snapshot)
    assert (r.snapshot / "docs" / "Prüfung Übersicht.docx").is_file()


def test_lock_present_raises(make_config):
    cfg = make_config()
    cfg.target.mkdir()
    (cfg.target / store.LOCK_NAME).write_text("")
    with pytest.raises(LockError):
        run_backup(cfg, now=T1)
    assert (cfg.target / store.LOCK_NAME).exists()


def test_unreadable_subdirectory_is_reported(make_config, monkeypatch):
    cfg = make_config()
    real = os.scandir

    def scandir(path="."):
        if Path(path).name == "sub":
            raise PermissionError(errno.EACCES, "denied", str(path))
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    r = run_backup(cfg, now=T1)
    assert r.failed == ["docs/sub"]
    assert any("docs/sub" in w for w in r.warnings)
    assert set(read_manifest(r.snapshot)) == ALL_KEYS - {"docs/sub/b.txt"}


def test_link_retries_after_permission_error_on_readonly_base(make_config, monkeypatch):
    cfg = make_config()
    r1 = run_backup(cfg, now=T1)
    real = os.link
    calls = []

    def link(src, dst, **kwargs):
        calls.append(src)
        if len(calls) == 1 and not Path(src).stat().st_mode & stat.S_IWRITE:
            raise PermissionError(errno.EACCES, "denied")
        return real(src, dst, **kwargs)

    monkeypatch.setattr(os, "link", link)
    r2 = run_backup(cfg, now=T2)
    assert r2.linked == 4 and r2.failed == []
    assert len(calls) == 5  # one retry
    assert os.path.samefile(r1.snapshot / "docs/a.txt", r2.snapshot / "docs/a.txt")
    for snap in (r1.snapshot, r2.snapshot):
        assert not (snap / "docs/a.txt").stat().st_mode & stat.S_IWRITE


def _fail_copy_for(monkeypatch, filename):
    real = store.copy_with_hash

    def flaky(src, dst):
        if Path(src).name == filename and "src" in Path(src).parts:
            raise SourceReadError(errno.EACCES, "locked")
        return real(src, dst)

    monkeypatch.setattr(store, "copy_with_hash", flaky)


def test_unreadable_changed_file_keeps_previous_version(make_config, monkeypatch):
    cfg = make_config()
    r1 = run_backup(cfg, now=T1)
    write_file(_src(cfg, "docs") / "sub" / "b.txt", "beta v2\n", mtime=1_000_000_000)
    _fail_copy_for(monkeypatch, "b.txt")
    r2 = run_backup(cfg, now=T2)
    assert r2.failed == ["docs/sub/b.txt"]
    assert read_manifest(r2.snapshot)["docs/sub/b.txt"] == read_manifest(r1.snapshot)["docs/sub/b.txt"]
    assert os.path.samefile(r1.snapshot / "docs/sub/b.txt", r2.snapshot / "docs/sub/b.txt")
    assert any("docs/sub/b.txt" in w and "previous version" in w for w in r2.warnings)


def test_unstattable_file_keeps_previous_version(make_config, monkeypatch):
    cfg = make_config()
    r1 = run_backup(cfg, now=T1)
    victim = _src(cfg, "docs") / "sub" / "b.txt"
    real_stat = Path.stat

    def stat_(self, *args, follow_symlinks=True, **kwargs):
        if self == victim and follow_symlinks:
            raise PermissionError(errno.EACCES, "denied", str(self))
        return real_stat(self, *args, follow_symlinks=follow_symlinks, **kwargs)

    monkeypatch.setattr(Path, "stat", stat_)
    r2 = run_backup(cfg, now=T2)
    monkeypatch.undo()
    assert r2.failed == ["docs/sub/b.txt"]
    assert "docs/sub/b.txt" in read_manifest(r2.snapshot)
    assert os.path.samefile(r1.snapshot / "docs/sub/b.txt", r2.snapshot / "docs/sub/b.txt")


def test_unreadable_file_keeps_previous_version_in_full_copy_mode(make_config, monkeypatch):
    cfg = make_config(allow_full_copy=True)
    monkeypatch.setattr(store, "supports_hardlinks", lambda target: False)
    r1 = run_backup(cfg, now=T1)
    write_file(_src(cfg, "docs") / "sub" / "b.txt", "beta v2\n", mtime=1_000_000_000)
    _fail_copy_for(monkeypatch, "b.txt")
    r2 = run_backup(cfg, now=T2)
    assert r2.failed == ["docs/sub/b.txt"]
    assert (r2.snapshot / "docs/sub/b.txt").read_text(encoding="utf-8") == "beta\n"
    assert not os.path.samefile(r1.snapshot / "docs/sub/b.txt", r2.snapshot / "docs/sub/b.txt")
    assert read_manifest(r2.snapshot)["docs/sub/b.txt"] == read_manifest(r1.snapshot)["docs/sub/b.txt"]


def test_broken_base_file_falls_back_to_copy(make_config):
    cfg = make_config()
    r1 = run_backup(cfg, now=T1)
    damaged = r1.snapshot / "docs" / "a.txt"
    os.chmod(damaged, stat.S_IREAD | stat.S_IWRITE)  # snapshot files are read-only
    damaged.unlink()  # damaged by hand
    r2 = run_backup(cfg, now=T2)
    assert r2.failed == []
    assert r2.copied == 1 and r2.linked == 3
    assert (r2.snapshot / "docs/a.txt").read_text(encoding="utf-8") == "alpha\n"
    assert any("docs/a.txt" in w for w in r2.warnings)
    r3 = run_backup(cfg, now=T3)
    assert r3.failed == [] and r3.linked == 4


def test_leftover_incomplete_file_is_not_removed(make_config):
    cfg = make_config()
    cfg.target.mkdir()
    stray = write_file(cfg.target / "notes.incomplete", "mine")
    r = run_backup(cfg, now=T1)
    assert r.snapshot in list_snapshots(cfg.target)
    assert stray.read_text(encoding="utf-8") == "mine"


def test_unreadable_base_manifest_copies_everything(make_config):
    cfg = make_config()
    r1 = run_backup(cfg, now=T1)
    manifest = r1.snapshot / store.MANIFEST_NAME
    os.chmod(manifest, stat.S_IWRITE | stat.S_IREAD)
    manifest.write_text("{broken", encoding="utf-8")
    r2 = run_backup(cfg, now=T2)
    assert r2.copied == 4 and r2.linked == 0 and r2.failed == []
    assert any(r1.snapshot.name in w for w in r2.warnings)
    dry = run_backup(cfg, dry_run=True, now=T3)
    assert dry.linked == 4  # newest manifest (r2) is fine again
