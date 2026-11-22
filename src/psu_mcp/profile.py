"""Operator-selected limits for one board power input."""

import math
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml


@dataclass(frozen=True)
class BoardInput:
    board: str
    input: str
    max_voltage: float
    max_current: float


def _limit(section: dict, key: str, selection: str) -> float:
    value = section.get(key)
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{selection}.{key} must be a finite positive number")
    return float(value)


@lru_cache(maxsize=1)
def _read_profile(path: str, selection: str) -> BoardInput:
    with Path(path).open(encoding="utf-8") as profile:
        data = yaml.safe_load(profile)
    if not isinstance(data, dict) or not isinstance(data.get("board"), str) or not data["board"]:
        raise ValueError("profile requires a nonempty board name")
    section = data.get(selection)
    if not isinstance(section, dict):
        raise ValueError(f"profile has no power input named {selection!r}")
    return BoardInput(
        data["board"],
        selection,
        _limit(section, "max_voltage", selection),
        _limit(section, "max_current", selection),
    )


def get_board_input() -> BoardInput | None:
    path = os.environ.get("PSU_BOARD_PROFILE", "").strip()
    selection = os.environ.get("PSU_BOARD_INPUT", "").strip()
    if not path:
        if selection:
            raise ValueError("PSU_BOARD_INPUT requires PSU_BOARD_PROFILE")
        return None
    if not selection:
        raise ValueError("PSU_BOARD_PROFILE requires an explicit PSU_BOARD_INPUT (e.g. psu)")
    try:
        return _read_profile(path, selection)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise ValueError(f"Cannot load PSU board profile {path!r}: {exc}") from exc
