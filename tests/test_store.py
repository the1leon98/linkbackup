from __future__ import annotations

import hashlib
import os
import stat
from datetime import datetime

import pytest

from conftest import write_file
from linkbackup import store
from linkbackup.store import (
    LOCK_NAME,
    FileEntry,
    LockError,
    SourceReadError,
    acquire_lock,
    copy_with_hash,
    list_snapshots,
    new_snapshot_name,
    protect_tree,
    read_manifest,
    remove_snapshot,
    supports_hardlinks,
    write_manifest,
)


def _complete_snapshot(target, name):
    snap = target / name
    snap.mkdir(parents=True)
    write_manifest(snap, {})
    return snap


def test_snapshot_name_and_collision(tmp_path):
    now = datetime(2026, 12, 3, 18, 0, 0)
    assert new_snapshot_name(tmp_path, now) == "2026-12-03_18-00-00"
    (tmp_path / "2026-12-03_18-00-00").mkdir()
    assert new_snapshot_name(tmp_path, now) == "2026-12-03_18-00-00_2"
    (tmp_path / "2026-12-03_18-00-00_2.incomplete").mkdir()
    assert new_snapshot_name(tmp_path, now) == "2026-12-03_18-00-00_3"


def test_list_snapshots_ignores_incomplete_and_foreign_dirs(tmp_path):
    b = _complete_snapshot(tmp_path, "2026-12-03_18-00-00_2")
    a = _complete_snapshot(tmp_path, "2026-12-03_18-00-00")
    c = _complete_snapshot(tmp_path, "2026-12-04_08-00-00")
    (tmp_path / "2026-12-05_08-00-00.incomplete").mkdir()
    write_file(tmp_path / "2026-12-05_08-00-00.incomplete" / "manifest.json", "{}")
    (tmp_path / "random").mkdir()
    write_file(tmp_path / "random" / "manifest.json", "{}")
    (tmp_path / "2026-12-06_08-00-00").mkdir()  # no manifest
    write_file(tmp_path / "linkbackup.log", "x")
    assert list_snapshots(tmp_path) == [a, b, c]


def test_list_snapshots_missing_target(tmp_path):
    assert list_snapshots(tmp_path / "nope") == []


def test_manifest_roundtrip_with_umlauts(tmp_path):
    entries = {
        "docs/Prüfung Übersicht.docx": FileEntry(size=12, mtime_ns=123456789, sha256="ab" * 32),
        "docs/sub/b.txt": FileEntry(size=0, mtime_ns=1, sha256="cd" * 32),
    }
    write_manifest(tmp_path, entries)
    assert read_manifest(tmp_path) == entries
    raw = (tmp_path / "manifest.json").read_text(encoding="utf-8")
    assert "Prüfung Übersicht" in raw
    assert '"format": 1' in raw


def test_supports_hardlinks_true_on_tmp(tmp_path):
    assert supports_hardlinks(tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_supports_hardlinks_false_when_link_fails(monkeypatch, tmp_path):
    def boom(*args, **kwargs):
        raise OSError("no hardlinks here")

    monkeypatch.setattr(os, "link", boom)
    assert supports_hardlinks(tmp_path) is False
    assert list(tmp_path.iterdir()) == []


def test_lock_blocks_second_run(tmp_path):
    with acquire_lock(tmp_path):
        with pytest.raises(LockError) as e:
            with acquire_lock(tmp_path):
                pass
    assert str(tmp_path / LOCK_NAME) in str(e.value) and "delete" in str(e.value)
    assert not (tmp_path / LOCK_NAME).exists()


def test_lock_released_on_exception(tmp_path):
    with pytest.raises(RuntimeError):
        with acquire_lock(tmp_path):
            raise RuntimeError("boom")
    assert not (tmp_path / LOCK_NAME).exists()
    with acquire_lock(tmp_path):
        pass


def test_copy_with_hash(tmp_path):
    content = b"hello world\n" * 200_000  # > 1 MiB, several blocks
    src = write_file(tmp_path / "src" / "f.bin", content, mtime=1_700_000_000)
    dst = tmp_path / "dst" / "f.bin"
    dst.parent.mkdir()
    digest = copy_with_hash(src, dst)
    assert dst.read_bytes() == content
    assert digest == hashlib.sha256(content).hexdigest()
    assert dst.stat().st_mtime_ns == src.stat().st_mtime_ns
    assert store.sha256_file(dst) == digest


def test_copy_with_hash_source_unreadable_raises_source_read_error(tmp_path):
    with pytest.raises(SourceReadError):
        copy_with_hash(tmp_path / "missing.txt", tmp_path / "out.txt")


def test_copy_with_hash_read_error_midway_is_source_read_error(monkeypatch, tmp_path):
    src = write_file(tmp_path / "s.txt", "data")

    class BrokenReader:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, n):
            raise OSError("disk error")

    real_open = open

    def fake_open(path, mode="r", *a, **kw):
        if str(path) == str(src):
            return BrokenReader()
        return real_open(path, mode, *a, **kw)

    monkeypatch.setattr("builtins.open", fake_open)
    with pytest.raises(SourceReadError):
        copy_with_hash(src, tmp_path / "out.txt")


def test_copy_with_hash_target_error_is_plain_oserror(tmp_path):
    src = write_file(tmp_path / "s.txt", "data")
    with pytest.raises(OSError) as e:
        copy_with_hash(src, tmp_path / "no_such_dir" / "out.txt")
    assert not isinstance(e.value, SourceReadError)


def test_protect_tree_makes_files_readonly(tmp_path):
    f = write_file(tmp_path / "root" / "sub" / "f.txt", "x")
    protect_tree(tmp_path / "root")
    assert not os.stat(f).st_mode & stat.S_IWRITE


def test_remove_snapshot_keeps_shared_files_readonly(tmp_path):
    a = _complete_snapshot(tmp_path, "2026-12-03_18-00-00")
    b = _complete_snapshot(tmp_path, "2026-12-04_18-00-00")
    a_file = write_file(a / "docs" / "f.txt", "shared")
    b_file = b / "docs" / "f.txt"
    b_file.parent.mkdir()
    os.link(a_file, b_file)
    protect_tree(a)
    protect_tree(b)
    remove_snapshot(tmp_path, a)
    assert not a.exists()
    assert b_file.read_text() == "shared"
    assert not os.stat(b_file).st_mode & stat.S_IWRITE


def test_remove_snapshot_incomplete_dir(tmp_path):
    inc = tmp_path / "2026-12-03_18-00-00.incomplete"
    f = write_file(inc / "docs" / "f.txt", "x")
    protect_tree(inc)
    keep = _complete_snapshot(tmp_path, "2026-12-02_18-00-00")
    kept = write_file(keep / "g.txt", "y")
    os.chmod(kept, stat.S_IWRITE | stat.S_IREAD)
    remove_snapshot(tmp_path, inc)
    assert not inc.exists()
    assert not f.exists()
    assert not os.stat(kept).st_mode & stat.S_IWRITE


@pytest.mark.parametrize(
    "content",
    [
        None,  # manifest file missing
        "{not json",
        b"\xff\xfe\x00garbage",
        "[]",
        '{"format": 1}',
        '{"format": 2, "files": {}}',
        '{"format": 1, "files": []}',
        '{"format": 1, "files": {"a": {"size": 1}}}',
    ],
)
def test_read_manifest_errors_name_the_snapshot(tmp_path, content):
    snap = tmp_path / "2026-12-03_18-00-00"
    snap.mkdir()
    if isinstance(content, bytes):
        (snap / "manifest.json").write_bytes(content)
    elif content is not None:
        (snap / "manifest.json").write_text(content, encoding="utf-8")
    with pytest.raises(store.ManifestError, match="2026-12-03_18-00-00"):
        read_manifest(snap)


def test_manifest_error_is_value_error():
    assert issubclass(store.ManifestError, ValueError)


def _corrupt_manifest(snapshot):
    manifest = snapshot / "manifest.json"
    os.chmod(manifest, stat.S_IWRITE | stat.S_IREAD)
    manifest.write_text("{broken", encoding="utf-8")


def test_describe_snapshots_marks_unreadable_manifest(tmp_path):
    a = _complete_snapshot(tmp_path, "2026-12-03_18-00-00")
    _complete_snapshot(tmp_path, "2026-12-04_18-00-00")
    _corrupt_manifest(a)
    infos = store.describe_snapshots(tmp_path)
    assert [i.name for i in infos] == ["2026-12-03_18-00-00", "2026-12-04_18-00-00"]
    assert infos[0].error and "2026-12-03_18-00-00" in infos[0].error
    assert infos[1].error is None
