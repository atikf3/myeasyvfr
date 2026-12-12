"""Print-only row compaction for the one-page briefing sheet (spec section 1).

The PDF must stay on one A4 page at full-size type for a typical briefing, so
repeated informational rows are folded together *at render time*. The briefing
model (JSON API, frontend) is untouched. Only rows that carry no verdict are
ever folded: a row with an OK, CAUTION, NOGO or INCOMPLETE flag, or a
checkable row, is always printed on its own line, unchanged (spec section 9:
never hide a flagged row).

Two foldings, both lossless:

* consecutive INFO rows with the same value, note and threshold become one row
  whose label lists every original label ("LSGL (dep) · LSGS (dest) density
  altitude" for three "not computed" rows);
* in a run of consecutive INFO rows with the same note, the note is printed in
  full on the first row and as a ditto mark on the others.
"""

from __future__ import annotations

from typing import Any

DITTO = "″"
_FOLDABLE_FLAGS = (None, "", "INFO")


def _foldable(item: dict[str, Any]) -> bool:
    return item.get("flag") in _FOLDABLE_FLAGS and not item.get("checkable")


def _same_content(a: dict[str, Any], b: dict[str, Any]) -> bool:
    keys = ("value", "note", "threshold")
    return all(a.get(k) == b.get(k) for k in keys)


def join_labels(labels: list[str]) -> str:
    """"A x", "B x" -> "A · B x" (common trailing words written once)."""
    words = [label.split() for label in labels]
    common = 0
    shortest = min(len(w) for w in words)
    while common < shortest - 1 and len({tuple(w[-common - 1:]) for w in words}) == 1:
        common += 1
    if common == 0:
        return " · ".join(labels)
    heads = [" ".join(w[:-common]) for w in words]
    return " · ".join(heads) + " " + " ".join(words[0][-common:])


def _merge_duplicates(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: list[list[dict[str, Any]]] = []
    for item in items:
        last = groups[-1] if groups else None
        if last and _foldable(item) and _foldable(last[0]) and _same_content(last[0], item):
            last.append(item)
        else:
            groups.append([item])
    merged = []
    for group in groups:
        if len(group) == 1:
            merged.append(group[0])
        else:
            merged.append({**group[0], "label": join_labels([str(i.get("label", ""))
                                                             for i in group])})
    return merged


def _ditto_notes(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    previous: dict[str, Any] | None = None
    for item in items:
        note = item.get("note")
        repeat = (previous is not None and note and _foldable(item) and _foldable(previous)
                  and previous.get("note") == note)
        out.append({**item, "note": DITTO} if repeat else item)
        previous = item
    return out


def compact_items(items: list[dict[str, Any]], drop: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    """The rows of one section as printed on the sheet (see module docstring).
    ``drop`` names labels the sheet already shows elsewhere (the DEMO DATA
    banner carries the unverified-profile row)."""
    kept = [i for i in items if i.get("label") not in drop]
    return _ditto_notes(_merge_duplicates(kept))
