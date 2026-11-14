"""Load and save config.yml, keeping its comments and layout."""

from __future__ import annotations

from pathlib import Path

from ruamel.yaml import YAML

_yaml = YAML()  # round-trip mode: comments survive a load/save
_yaml.indent(mapping=2, sequence=4, offset=2)


def load_config(path: Path):
    with open(path, encoding="utf-8") as fh:
        config = _yaml.load(fh) or {}
    for key in ("job_titles", "exclude"):
        if config.get(key) is None:
            config[key] = []
        config[key] = _as_str_list(config, key)
    if config.get("sources") is None:
        config["sources"] = {}
    config.setdefault("allow_unstated_region", True)
    return config


def _as_str_list(config, key):
    items = config[key]
    if not isinstance(items, list):
        raise ValueError(f"config.yml: {key} must be a list")
    for i, item in enumerate(items):
        items[i] = str(item)
    return items


def save_config(config, path: Path) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        _yaml.dump(config, fh)
