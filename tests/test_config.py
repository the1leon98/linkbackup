from pathlib import Path

import pytest

from linkbackup.config import ConfigError, load_config


def test_valid_config_loads(make_config, tmp_path):
    cfg = make_config(keep=5)
    assert cfg.keep == 5 and cfg.allow_full_copy is False
    assert [s.name for s in cfg.sources] == ["docs", "code"]
    assert cfg.target == (tmp_path / "target").resolve()
    assert cfg.sources[0].path == (tmp_path / "src" / "docs").resolve()


def test_allow_full_copy_true(make_config):
    assert make_config(allow_full_copy=True).allow_full_copy is True


def test_defaults(tmp_path):
    (tmp_path / "s").mkdir()
    cfg_file = tmp_path / "c.toml"
    cfg_file.write_text(
        f'target = "{(tmp_path / "t").as_posix()}"\n[[sources]]\nname = "s"\npath = "{(tmp_path / "s").as_posix()}"\n'
    )
    cfg = load_config(cfg_file)
    assert cfg.keep == 10
    assert cfg.allow_full_copy is False
    assert cfg.sources[0].exclude == ()


def test_exclude_loaded(make_config, tmp_path):
    src = tmp_path / "src" / "docs"
    cfg = make_config(sources=[{"name": "docs", "path": str(src), "exclude": ["*.tmp", "cache"]}])
    assert cfg.sources[0].exclude == ("*.tmp", "cache")


@pytest.mark.parametrize("keep", [0, 1001, "10"])
def test_keep_out_of_range_or_wrong_type(make_config, tmp_path, keep):
    with pytest.raises(ConfigError, match="keep"):
        if isinstance(keep, str):
            # make_config writes keep as a bare TOML literal; "10" needs quoting
            make_config(keep=f'"{keep}"')
        else:
            make_config(keep=keep)


@pytest.mark.parametrize("keep", [1, 1000])
def test_keep_bounds_accepted(make_config, keep):
    assert make_config(keep=keep).keep == keep


def test_missing_file(tmp_path):
    missing = tmp_path / "nope.toml"
    with pytest.raises(ConfigError, match="nope.toml"):
        load_config(missing)


def test_invalid_toml(tmp_path):
    f = tmp_path / "bad.toml"
    f.write_text("this is = = not toml")
    with pytest.raises(ConfigError):
        load_config(f)


def test_no_sources(make_config):
    with pytest.raises(ConfigError, match="sources"):
        make_config(sources=[])


def test_duplicate_source_names(make_config, tmp_path):
    src = tmp_path / "src"
    with pytest.raises(ConfigError, match="docs"):
        make_config(
            sources=[
                {"name": "docs", "path": str(src / "docs")},
                {"name": "docs", "path": str(src / "code")},
            ]
        )


@pytest.mark.parametrize("name", ["", "a/b", "../x", "a b"])
def test_invalid_source_name(make_config, tmp_path, name):
    with pytest.raises(ConfigError, match="name"):
        make_config(sources=[{"name": name, "path": str(tmp_path / "src" / "docs")}])


def test_source_path_missing(make_config, tmp_path):
    missing = tmp_path / "src" / "ghost"
    with pytest.raises(ConfigError, match="ghost"):
        make_config(sources=[{"name": "ghost", "path": str(missing)}])


def test_target_inside_source(tmp_path):
    (tmp_path / "s").mkdir()
    f = tmp_path / "c.toml"
    f.write_text(
        f'target = "{(tmp_path / "s" / "backups").as_posix()}"\n[[sources]]\nname = "s"\npath = "{(tmp_path / "s").as_posix()}"\n'
    )
    with pytest.raises(ConfigError, match="target"):
        load_config(f)


def test_source_inside_target(tmp_path):
    (tmp_path / "t" / "s").mkdir(parents=True)
    f = tmp_path / "c.toml"
    f.write_text(
        f'target = "{(tmp_path / "t").as_posix()}"\n[[sources]]\nname = "s"\npath = "{(tmp_path / "t" / "s").as_posix()}"\n'
    )
    with pytest.raises(ConfigError, match="target"):
        load_config(f)


def test_target_parent_missing(tmp_path):
    (tmp_path / "s").mkdir()
    f = tmp_path / "c.toml"
    f.write_text(
        f'target = "{(tmp_path / "usb" / "backups").as_posix()}"\n[[sources]]\nname = "s"\npath = "{(tmp_path / "s").as_posix()}"\n'
    )
    with pytest.raises(ConfigError, match="usb"):
        load_config(f)


def test_example_config_parses():
    import tomllib
    from pathlib import Path

    path = Path(__file__).resolve().parent.parent / "linkbackup.example.toml"
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    assert {"target", "keep", "allow_full_copy", "sources"} <= data.keys()
    assert data["sources"][0]["name"] == "ausbildung"


def test_source_names_differing_only_in_case(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    f = tmp_path / "c.toml"
    f.write_text(
        f'target = "{(tmp_path / "t").as_posix()}"\n'
        f'[[sources]]\nname = "Docs"\npath = "{(tmp_path / "a").as_posix()}"\n'
        f'[[sources]]\nname = "docs"\npath = "{(tmp_path / "b").as_posix()}"\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="(?i)duplicate source name"):
        load_config(f)


def test_config_not_utf8(tmp_path):
    f = tmp_path / "c.toml"
    f.write_bytes(b'target = "E:/Backups \xff\xfe"\n')
    with pytest.raises(ConfigError, match="c.toml"):
        load_config(f)


def test_relative_paths_resolve_against_config_folder(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "cfg"
    (cfg_dir / "data").mkdir(parents=True)
    f = cfg_dir / "linkbackup.toml"
    f.write_text(
        'target = "backups"\n[[sources]]\nname = "data"\npath = "data"\n', encoding="utf-8"
    )
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    config = load_config(Path("../cfg/linkbackup.toml"))
    assert config.target == (cfg_dir / "backups").resolve()
    assert config.sources[0].path == (cfg_dir / "data").resolve()
