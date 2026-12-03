from __future__ import annotations

import os
from pathlib import Path

import pytest

from linkbackup.config import Config, load_config


def write_file(path: Path, content: str | bytes, mtime: float | None = None) -> Path:
    """Write content to path (creating parent folders) and optionally set its mtime."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, str):
        path.write_text(content, encoding="utf-8")
    else:
        path.write_bytes(content)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _toml_str(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


@pytest.fixture
def make_config(tmp_path):
    """Return factory(keep=10, allow_full_copy=False, sources=None) -> Config.

    Creates sources "docs" (a.txt, sub/b.txt) and "code" (main.py, README.md)
    under tmp_path/"src", uses tmp_path/"target" as target, writes
    tmp_path/"config.toml" and loads it.

    `sources`, if given, replaces the default sources config: a list of dicts
    as they appear in the TOML, e.g. [{"name": "docs", "path": "...",
    "exclude": ["*.tmp"]}]. Values are written verbatim; no folders are created.
    """

    def factory(keep=10, allow_full_copy=False, sources=None) -> Config:
        src = tmp_path / "src"
        write_file(src / "docs" / "a.txt", "alpha\n")
        write_file(src / "docs" / "sub" / "b.txt", "beta\n")
        write_file(src / "code" / "main.py", "print('hi')\n")
        write_file(src / "code" / "README.md", "# code\n")
        if sources is None:
            sources = [
                {"name": "docs", "path": str(src / "docs")},
                {"name": "code", "path": str(src / "code")},
            ]
        lines = [
            f"target = {_toml_str(str(tmp_path / 'target'))}",
            f"keep = {keep}",
            f"allow_full_copy = {'true' if allow_full_copy else 'false'}",
        ]
        for s in sources:
            lines.append("")
            lines.append("[[sources]]")
            for key, val in s.items():
                if isinstance(val, list):
                    rendered = "[" + ", ".join(_toml_str(v) for v in val) + "]"
                else:
                    rendered = _toml_str(val)
                lines.append(f"{key} = {rendered}")
        cfg_path = tmp_path / "config.toml"
        cfg_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return load_config(cfg_path)

    return factory
