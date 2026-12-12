"""Strict shape of minima-profile thresholds (spec 5b, 6.4, 9). Pure, no I/O.

One validator shared by every boundary that accepts thresholds: the YAML
loader (via ``MinimaProfile``), the private-profile API and the per-request
``minima_override``. The minima engine applies the same rules defensively to
whatever reaches it (e.g. rows stored before this validation existed), so a bad
value degrades to an INCOMPLETE "Minima profile" row, never a crash.

Rules for the keys the engine reads (anything else is kept, for forward
compatibility): numeric keys are int/float, NOT bool, finite, 0 <= v <= 1e9;
list keys are lists of strings; bool keys (``night_vfr_allowed``) are true/false; ``bands`` is a dict whose values follow the
numeric rule. Absent keys are fine; their meaning is unchanged.
"""

from __future__ import annotations

from typing import Any

MAX_THRESHOLD = 1e9

NUMERIC_KEYS = frozenset({
    "visibility_min_km",
    "ceiling_min_ft_agl",
    "wind_max_kt",
    "crosswind_max_kt",
    "gust_spread_max_kt",
    "metar_max_age_min",
    "reserve_time_h",
})
LIST_KEYS = frozenset({"phenomena_nogo", "phenomena_caution"})
BOOL_KEYS = frozenset({"night_vfr_allowed"})
BANDS_KEY = "bands"

_NUMBER_RULE = f"must be a number (not true/false) between 0 and {MAX_THRESHOLD:g}"


def is_valid_number(value: Any) -> bool:
    """int/float (not bool), finite, within [0, MAX_THRESHOLD].

    Written as a range test so NaN, inf and arbitrarily huge ints all fail
    without any float conversion that could overflow.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return 0 <= value <= MAX_THRESHOLD


def _is_str_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _bands_problems(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {BANDS_KEY: "must be a mapping of band name to number"}
    return {f"{BANDS_KEY}.{bkey}": _NUMBER_RULE
            for bkey, bval in value.items() if not is_valid_number(bval)}


def _key_problems(key: str, value: Any) -> dict[str, str]:
    """Problems for one top-level key; unknown keys have none."""
    if key in NUMERIC_KEYS and not is_valid_number(value):
        return {key: _NUMBER_RULE}
    if key in BOOL_KEYS and not isinstance(value, bool):
        return {key: "must be true or false"}
    if key in LIST_KEYS and not _is_str_list(value):
        return {key: "must be a list of text codes"}
    if key == BANDS_KEY:
        return _bands_problems(value)
    return {}


def threshold_problems(thresholds: Any) -> dict[str, str]:
    """Map each offending key (``bands.<k>`` for band values) to a reason."""
    if not isinstance(thresholds, dict):
        return {"thresholds": "must be a mapping of key to value"}
    problems: dict[str, str] = {}
    for key, value in thresholds.items():
        problems.update(_key_problems(key, value))
    return problems


def validate_thresholds(thresholds: Any) -> dict:
    """Return ``thresholds`` unchanged, or raise ValueError naming every bad key."""
    problems = threshold_problems(thresholds)
    if problems:
        raise ValueError("; ".join(f"{k} {why}" for k, why in problems.items()))
    return thresholds
