"""Verify snapshot integrity against its manifest."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from linkbackup.store import read_manifest, sha256_file


@dataclass
class VerifyReport:
    snapshot: str
    checked: int
    missing: list[str]
    corrupted: list[str]

    @property
    def ok(self) -> bool:
        return not self.missing and not self.corrupted


def verify_snapshot(snapshot: Path) -> VerifyReport:
    manifest = read_manifest(snapshot)
    missing: list[str] = []
    corrupted: list[str] = []
    for key, entry in manifest.items():
        path = snapshot / key
        if not path.is_file():
            missing.append(key)
            continue
        try:
            if sha256_file(path) != entry.sha256:
                corrupted.append(key)
        except OSError:
            corrupted.append(key)
    return VerifyReport(snapshot.name, len(manifest), sorted(missing), sorted(corrupted))
