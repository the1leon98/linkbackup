"""Configuration loading and validation."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_KEEP = 10
MIN_KEEP = 1
MAX_KEEP = 1000
_NAME_RE = re.compile(r"[A-Za-z0-9_-]+")


class ConfigError(Exception):
    """Raised when the configuration file is missing or invalid."""


@dataclass(frozen=True)
class Source:
    name: str
    path: Path
    exclude: tuple[str, ...]


@dataclass(frozen=True)
class Config:
    target: Path
    keep: int
    allow_full_copy: bool
    sources: tuple[Source, ...]


def _normalize(value: str, base_dir: Path) -> Path:
    """Resolve value; a relative path is taken relative to base_dir (the config folder)."""
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = base_dir / path
    return path.resolve()


def _require_str(value: object, key: str) -> str:
    if not isinstance(value, str) or not value:
        raise ConfigError(f"'{key}' must be a non-empty string")
    return value


def _parse_source(raw: object, index: int, base_dir: Path) -> Source:
    if not isinstance(raw, dict):
        raise ConfigError(f"sources[{index}] must be a table")
    name = raw.get("name")
    if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
        raise ConfigError(
            f"sources[{index}].name {name!r} is invalid: use only letters, digits, '_' and '-'"
        )
    path = _normalize(_require_str(raw.get("path"), f"sources[{index}].path"), base_dir)
    if not path.is_dir():
        raise ConfigError(f"source '{name}': path does not exist or is not a folder: {path}")
    exclude = raw.get("exclude", [])
    if not isinstance(exclude, list) or not all(isinstance(e, str) for e in exclude):
        raise ConfigError(f"source '{name}': 'exclude' must be a list of strings")
    return Source(name=name, path=path, exclude=tuple(exclude))


def load_config(path: Path) -> Config:
    path = Path(path)
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except FileNotFoundError:
        raise ConfigError(f"config file not found: {path}") from None
    except OSError as exc:
        raise ConfigError(f"cannot read config file {path}: {exc}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML in {path}: {exc}") from None
    except UnicodeDecodeError as exc:
        raise ConfigError(f"config file {path} is not valid UTF-8: {exc}") from None

    base_dir = path.absolute().parent
    target = _normalize(_require_str(data.get("target"), "target"), base_dir)
    if not target.parent.is_dir():
        raise ConfigError(f"'target' parent folder does not exist: {target.parent}")

    keep = data.get("keep", DEFAULT_KEEP)
    if isinstance(keep, bool) or not isinstance(keep, int) or not MIN_KEEP <= keep <= MAX_KEEP:
        raise ConfigError(f"'keep' must be an integer between {MIN_KEEP} and {MAX_KEEP}, got {keep!r}")

    allow_full_copy = data.get("allow_full_copy", False)
    if not isinstance(allow_full_copy, bool):
        raise ConfigError(f"'allow_full_copy' must be true or false, got {allow_full_copy!r}")

    raw_sources = data.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        raise ConfigError("'sources' must contain at least one [[sources]] entry")
    sources = tuple(_parse_source(raw, i, base_dir) for i, raw in enumerate(raw_sources))

    seen: set[str] = set()
    for src in sources:
        # Case-insensitive: on Windows "Docs" and "docs" would be the same folder.
        if src.name.casefold() in seen:
            raise ConfigError(
                f"duplicate source name: '{src.name}' (names must differ in more than case)"
            )
        seen.add(src.name.casefold())
        if target.is_relative_to(src.path):
            raise ConfigError(f"'target' {target} must not be inside source '{src.name}' ({src.path})")
        if src.path.is_relative_to(target):
            raise ConfigError(f"source '{src.name}' ({src.path}) must not be inside 'target' {target}")

    return Config(target=target, keep=keep, allow_full_copy=allow_full_copy, sources=sources)
