from __future__ import annotations

import os
import stat
import subprocess
import sys

from linkbackup import __version__, store
from linkbackup.cli import main


def run(cfg_path, *args):
    return main(["--config", str(cfg_path), *args])


def test_backup_then_list(make_config, tmp_path, capsys):
    config = make_config()
    cfg = tmp_path / "config.toml"
    assert run(cfg, "backup") == 0
    capsys.readouterr()
    assert run(cfg, "list") == 0
    name = store.list_snapshots(config.target)[0].name
    assert name in capsys.readouterr().out


def test_list_empty(make_config, tmp_path, capsys):
    make_config()
    assert run(tmp_path / "config.toml", "list") == 0
    assert "No snapshots found." in capsys.readouterr().out


def test_backup_runs_prune(make_config, tmp_path):
    config = make_config(keep=2)
    for _ in range(3):
        assert run(tmp_path / "config.toml", "backup") == 0
    assert len(store.list_snapshots(config.target)) == 2


def test_backup_summary(make_config, tmp_path, capsys):
    make_config()
    assert run(tmp_path / "config.toml", "backup") == 0
    out = capsys.readouterr().out
    assert "copied" in out and "linked" in out


def test_backup_dry_run_creates_nothing(make_config, tmp_path, capsys):
    config = make_config()
    assert run(tmp_path / "config.toml", "backup", "--dry-run") == 0
    assert store.list_snapshots(config.target) == []
    assert not (config.target / "linkbackup.log").exists()


def test_backup_writes_log_file(make_config, tmp_path):
    config = make_config()
    assert run(tmp_path / "config.toml", "backup") == 0
    name = store.list_snapshots(config.target)[0].name
    log = (config.target / "linkbackup.log").read_text(encoding="utf-8")
    assert name in log


def test_prune_command(make_config, tmp_path, capsys):
    config = make_config(keep=10)
    for _ in range(3):
        run(tmp_path / "config.toml", "backup")
    config_keep = make_config(keep=1)  # rewrites config with keep=1
    assert config_keep.keep == 1
    assert run(tmp_path / "config.toml", "prune", "--dry-run") == 0
    assert len(store.list_snapshots(config.target)) == 3
    assert run(tmp_path / "config.toml", "prune") == 0
    assert len(store.list_snapshots(config.target)) == 1


def test_config_error_exit_2(tmp_path, capsys):
    assert run(tmp_path / "missing.toml", "list") == 2
    err = capsys.readouterr().err
    assert err.startswith("error:")
    assert "Traceback" not in err


def test_backup_error_exit_1(make_config, tmp_path, monkeypatch, capsys):
    make_config()
    monkeypatch.setattr(store, "supports_hardlinks", lambda target: False)
    assert run(tmp_path / "config.toml", "backup") == 1
    err = capsys.readouterr().err
    assert "NTFS" in err and "Traceback" not in err


def test_failed_files_exit_1(make_config, tmp_path, monkeypatch, capsys):
    make_config()
    real = store.copy_with_hash

    def flaky(src, dst):
        if src.name == "a.txt":
            raise store.SourceReadError("denied")
        return real(src, dst)

    monkeypatch.setattr(store, "copy_with_hash", flaky)
    assert run(tmp_path / "config.toml", "backup") == 1
    assert "a.txt" in capsys.readouterr().out


def test_verify_all_exit_codes(make_config, tmp_path, capsys):
    config = make_config()
    cfg = tmp_path / "config.toml"
    run(cfg, "backup")
    assert run(cfg, "verify", "--all") == 0
    assert run(cfg, "verify") == 0
    snap = store.list_snapshots(config.target)[0]
    victim = snap / "docs" / "a.txt"
    os.chmod(victim, stat.S_IWRITE | stat.S_IREAD)
    victim.write_text("tampered\n", encoding="utf-8")
    capsys.readouterr()
    assert run(cfg, "verify", "--all") == 1
    assert "docs/a.txt" in capsys.readouterr().out
    assert run(cfg, "verify", snap.name) == 1


def test_restore_and_conflict(make_config, tmp_path, capsys):
    make_config()
    cfg = tmp_path / "config.toml"
    run(cfg, "backup")
    dest = tmp_path / "out"
    assert run(cfg, "restore", "latest", "--to", str(dest)) == 0
    assert (dest / "docs" / "a.txt").exists()
    capsys.readouterr()
    assert run(cfg, "restore", "latest", "--to", str(dest)) == 1
    assert capsys.readouterr().err.startswith("error:")
    assert run(cfg, "restore", "latest", "--to", str(dest), "--force") == 0


def test_restore_unknown_snapshot(make_config, tmp_path):
    make_config()
    assert run(tmp_path / "config.toml", "restore", "nope", "--to", str(tmp_path / "o")) == 1


def test_version(capsys):
    try:
        main(["--version"])
    except SystemExit as exc:
        assert exc.code == 0
    assert __version__ in capsys.readouterr().out


def test_python_dash_m():
    out = subprocess.run(
        [sys.executable, "-m", "linkbackup", "--version"],
        capture_output=True, text=True, check=True,
    )
    assert out.stdout.strip().endswith("1.0.0")


def test_failed_file_survives_prune_with_keep_1(make_config, tmp_path, monkeypatch):
    config = make_config(keep=1)
    cfg = tmp_path / "config.toml"
    assert run(cfg, "backup") == 0
    b = tmp_path / "src" / "docs" / "sub" / "b.txt"
    b.write_text("beta v2\n", encoding="utf-8")
    os.utime(b, (1_000_000_000, 1_000_000_000))
    real = store.copy_with_hash

    def flaky(src, dst):
        if src == b:
            raise store.SourceReadError(13, "locked")
        return real(src, dst)

    monkeypatch.setattr(store, "copy_with_hash", flaky)
    assert run(cfg, "backup") == 1
    [snap] = store.list_snapshots(config.target)
    assert (snap / "docs" / "sub" / "b.txt").read_text(encoding="utf-8") == "beta\n"
    assert "docs/sub/b.txt" in store.read_manifest(snap)


def _corrupt(snapshot):
    manifest = snapshot / "manifest.json"
    os.chmod(manifest, stat.S_IWRITE | stat.S_IREAD)
    manifest.write_text("{broken", encoding="utf-8")


def test_list_and_verify_with_corrupt_manifest(make_config, tmp_path, capsys):
    config = make_config()
    cfg = tmp_path / "config.toml"
    run(cfg, "backup")
    run(cfg, "backup")
    first, second = store.list_snapshots(config.target)
    _corrupt(first)
    capsys.readouterr()
    assert run(cfg, "list") == 0
    out = capsys.readouterr().out
    assert f"{first.name}  manifest unreadable" in out and second.name in out
    assert run(cfg, "verify", "--all") == 1
    captured = capsys.readouterr()
    assert f"{first.name}: FAILED" in captured.out
    assert f"{second.name}: OK" in captured.out
    assert "Traceback" not in captured.err


def test_manifest_error_maps_to_exit_1(make_config, tmp_path, monkeypatch, capsys):
    make_config()

    def boom(target):
        raise store.ManifestError("manifest of snapshot X is unreadable")

    monkeypatch.setattr(store, "describe_snapshots", boom)
    assert run(tmp_path / "config.toml", "list") == 1
    assert capsys.readouterr().err.startswith("error: manifest of snapshot X")


def test_restore_with_corrupt_manifest_exit_1(make_config, tmp_path, capsys):
    config = make_config()
    cfg = tmp_path / "config.toml"
    run(cfg, "backup")
    _corrupt(store.list_snapshots(config.target)[0])
    capsys.readouterr()
    assert run(cfg, "restore", "latest", "--to", str(tmp_path / "out")) == 1
    err = capsys.readouterr().err
    assert err.startswith("error: manifest of snapshot") and "Traceback" not in err
    assert not (tmp_path / "out").exists()


def test_backup_dry_run_reports_snapshot_pruned_by_new_one(make_config, tmp_path, capsys):
    config = make_config(keep=1)
    cfg = tmp_path / "config.toml"
    assert run(cfg, "backup") == 0
    [snap] = store.list_snapshots(config.target)
    capsys.readouterr()
    assert run(cfg, "backup", "--dry-run") == 0
    assert f"Would remove snapshot: {snap.name}" in capsys.readouterr().out
    assert store.list_snapshots(config.target) == [snap]


def test_aborted_backup_is_logged(make_config, tmp_path, monkeypatch, capsys):
    config = make_config()
    monkeypatch.setattr(store, "supports_hardlinks", lambda target: False)
    assert run(tmp_path / "config.toml", "backup") == 1
    log = (config.target / "linkbackup.log").read_text(encoding="utf-8")
    assert "ERROR" in log and "NTFS" in log
    err = capsys.readouterr().err
    assert err.count("NTFS") == 1 and "warning:" not in err
