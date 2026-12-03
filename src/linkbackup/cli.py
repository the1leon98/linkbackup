"""Command line interface: `linkbackup <command>`."""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

from linkbackup import __version__, store
from linkbackup.config import Config, ConfigError, load_config
from linkbackup.prune import prune
from linkbackup.restore import RestoreError, resolve_snapshot, restore_snapshot
from linkbackup.snapshot import BackupError, run_backup
from linkbackup.verify import verify_snapshot

log = logging.getLogger("linkbackup")


def format_size(num_bytes: int) -> str:
    """Return a human-readable size such as '1.5 MB'."""
    if num_bytes < 1024:
        return f"{num_bytes} B"
    size = float(num_bytes)
    for unit in ("KB", "MB", "GB"):
        size /= 1024
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}"
    raise AssertionError("unreachable")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="linkbackup", description="Hardlink-based versioned folder backups."
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument(
        "--config", default="linkbackup.toml", help="path to the config file"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("backup", help="create a new snapshot")
    p.add_argument("--dry-run", action="store_true", help="only show what would happen")
    sub.add_parser("list", help="list snapshots")
    p = sub.add_parser("prune", help="remove old snapshots beyond 'keep'")
    p.add_argument("--dry-run", action="store_true", help="only show what would be removed")
    p = sub.add_parser("restore", help="restore a snapshot")
    p.add_argument("snapshot", help="snapshot name or 'latest'")
    p.add_argument("--to", required=True, help="destination folder")
    p.add_argument("--source", help="restore only this source")
    p.add_argument("--force", action="store_true", help="overwrite existing files")
    p = sub.add_parser("verify", help="check snapshot integrity")
    group = p.add_mutually_exclusive_group()
    group.add_argument("snapshot", nargs="?", default="latest")
    group.add_argument("--all", action="store_true", help="verify every snapshot")
    return parser


def _cmd_backup(config: Config, args: argparse.Namespace) -> int:
    if args.dry_run:
        result = run_backup(config, dry_run=True)
        # The new snapshot would count too, so one fewer existing one is kept.
        removed = prune(config.target, config.keep - 1, dry_run=True)
        print(f"Dry run: would copy {result.copied} files "
              f"({format_size(result.bytes_copied)}), link {result.linked} files.")
        for path in removed:
            print(f"Would remove snapshot: {path.name}")
        return _report_failed(result.failed)

    start = time.monotonic()
    result = run_backup(config)
    name = result.snapshot.name if result.snapshot else "?"
    log.info("Created snapshot %s: %d copied, %d linked, %d failed",
             name, result.copied, result.linked, len(result.failed))
    with store.acquire_lock(config.target):
        removed = prune(config.target, config.keep)
    duration = time.monotonic() - start
    print(f"Snapshot {name}: {result.copied} copied "
          f"({format_size(result.bytes_copied)}), {result.linked} linked, "
          f"{duration:.1f}s")
    if removed:
        print(f"Removed {len(removed)} old snapshot(s): "
              + ", ".join(p.name for p in removed))
    return _report_failed(result.failed)


def _report_failed(failed: list[str]) -> int:
    if not failed:
        return 0
    print(f"{len(failed)} file(s) failed:")
    for key in failed:
        print(f"  {key}")
    return 1


def _cmd_list(config: Config, args: argparse.Namespace) -> int:
    infos = store.describe_snapshots(config.target)
    if not infos:
        print("No snapshots found.")
        return 0
    for info in infos:
        if info.error:
            print(f"{info.name}  manifest unreadable")
            continue
        print(f"{info.name}  {info.file_count} files  new: {format_size(info.new_bytes)}")
    return 0


def _cmd_prune(config: Config, args: argparse.Namespace) -> int:
    if args.dry_run:
        removed = prune(config.target, config.keep, dry_run=True)
        verb = "Would remove"
    else:
        with store.acquire_lock(config.target):
            removed = prune(config.target, config.keep)
        verb = "Removed"
    for path in removed:
        print(f"{verb} snapshot: {path.name}")
    if not removed:
        print("Nothing to prune.")
    return 0


def _cmd_restore(config: Config, args: argparse.Namespace) -> int:
    count = restore_snapshot(
        config.target, args.snapshot, Path(args.to),
        source=args.source, force=args.force,
    )
    print(f"Restored {count} file(s) to {args.to}.")
    return 0


def _cmd_verify(config: Config, args: argparse.Namespace) -> int:
    if args.all:
        snapshots = store.list_snapshots(config.target)
        if not snapshots:
            raise RestoreError(f"No snapshots found in {config.target}.")
    else:
        snapshots = [resolve_snapshot(config.target, args.snapshot)]
    exit_code = 0
    for snapshot in snapshots:
        report = verify_snapshot(snapshot)
        if report.ok:
            print(f"{report.snapshot}: OK ({report.checked} files checked)")
            continue
        exit_code = 1
        print(f"{report.snapshot}: FAILED ({report.checked} files checked)")
        if report.error:
            print(f"  {report.error}")
        for key in report.missing:
            print(f"  missing: {key}")
        for key in report.corrupted:
            print(f"  corrupted: {key}")
    return exit_code


_COMMANDS = {
    "backup": _cmd_backup,
    "list": _cmd_list,
    "prune": _cmd_prune,
    "restore": _cmd_restore,
    "verify": _cmd_verify,
}


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    old_level = log.level
    log.setLevel(logging.INFO)
    handlers: list[logging.Handler] = []
    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setLevel(logging.WARNING)
    stderr_handler.setFormatter(logging.Formatter("warning: %(message)s"))
    # Errors are printed as "error: ..." below; only the log file gets them via logging.
    stderr_handler.addFilter(lambda record: record.levelno < logging.ERROR)
    handlers.append(stderr_handler)
    log.addHandler(stderr_handler)
    try:
        config = load_config(Path(args.config))
        if args.command == "backup" and not args.dry_run:
            config.target.mkdir(exist_ok=True)
            file_handler = logging.FileHandler(
                config.target / "linkbackup.log", encoding="utf-8"
            )
            file_handler.setLevel(logging.INFO)
            file_handler.setFormatter(
                logging.Formatter("%(asctime)s %(levelname)s %(message)s")
            )
            handlers.append(file_handler)
            log.addHandler(file_handler)
        return _COMMANDS[args.command](config, args)
    except ConfigError as exc:
        log.error("%s", exc)
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (BackupError, store.LockError, store.ManifestError, RestoreError, OSError) as exc:
        log.error("%s", exc)
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        for handler in handlers:
            log.removeHandler(handler)
            handler.close()
        log.setLevel(old_level)
