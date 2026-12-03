from __future__ import annotations

import os
import stat
from datetime import datetime

from linkbackup.snapshot import run_backup
from linkbackup.verify import verify_snapshot

T0 = datetime(2026, 12, 3, 18, 0, 0)


def test_verify_ok(make_config):
    cfg = make_config()
    snap = run_backup(cfg, now=T0).snapshot
    report = verify_snapshot(snap)
    assert report.ok
    assert report.checked == 4
    assert report.snapshot == snap.name
    assert report.missing == [] and report.corrupted == []


def test_verify_detects_corruption(make_config):
    cfg = make_config()
    snap = run_backup(cfg, now=T0).snapshot
    victim = snap / "docs" / "a.txt"
    os.chmod(victim, stat.S_IWRITE | stat.S_IREAD)
    victim.write_text("tampered\n", encoding="utf-8")
    report = verify_snapshot(snap)
    assert not report.ok
    assert report.corrupted == ["docs/a.txt"]
    assert report.missing == []


def test_verify_detects_missing(make_config):
    cfg = make_config()
    snap = run_backup(cfg, now=T0).snapshot
    victim = snap / "code" / "main.py"
    os.chmod(victim, stat.S_IWRITE | stat.S_IREAD)
    victim.unlink()
    report = verify_snapshot(snap)
    assert not report.ok
    assert report.missing == ["code/main.py"]
    assert report.corrupted == []


def test_verify_unreadable_manifest_is_reported(make_config):
    r = run_backup(make_config(), now=T0)
    manifest = r.snapshot / "manifest.json"
    os.chmod(manifest, stat.S_IWRITE | stat.S_IREAD)
    manifest.write_text("{broken", encoding="utf-8")
    report = verify_snapshot(r.snapshot)
    assert not report.ok
    assert report.error and r.snapshot.name in report.error
