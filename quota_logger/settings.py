"""User preferences shared by the Config and History apps."""
from __future__ import annotations

import json
from pathlib import Path

from .collector import DEFAULT_DATABASE

SETTINGS_FILE = DEFAULT_DATABASE.parent / "settings.json"
DEFAULT_HISTORY_COUNT = 100


def history_count(path: Path | None = None) -> int:
    try:
        data = json.loads((path or SETTINGS_FILE).read_text(encoding="utf-8"))
        value = data.get("history_count")
        if type(value) is int and value > 0:
            return value
    except (OSError, ValueError, AttributeError):
        pass
    return DEFAULT_HISTORY_COUNT


def save_history_count(value: int, path: Path | None = None) -> None:
    if type(value) is not int or value < 1:
        raise ValueError("History count must be a positive whole number")
    path = path or SETTINGS_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    data["history_count"] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
