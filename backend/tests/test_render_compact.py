"""Print-only row compaction (render/compact.py): lossless, never folds a flagged row."""

import pytest

from app.render.compact import DITTO, compact_items, join_labels


def _row(label, value="not computed", note="no METAR", flag=None, **kw):
    return {"label": label, "value": value, "note": note, "flag": flag, **kw}


def test_identical_info_rows_fold_into_one_row_listing_every_label():
    rows = [_row("LSGL (dep) density altitude"), _row("LSGS (dest) density altitude"),
            _row("LSGG (altn) density altitude")]
    out = compact_items(rows)
    assert [r["label"] for r in out] == [
        "LSGL (dep) · LSGS (dest) · LSGG (altn) density altitude"]


def test_folded_row_keeps_value_and_note():
    out = compact_items([_row("A x"), _row("B x")])
    assert (out[0]["value"], out[0]["note"]) == ("not computed", "no METAR")


@pytest.mark.parametrize("flag", ["OK", "CAUTION", "NOGO", "INCOMPLETE"])
def test_flagged_rows_are_never_folded(flag):
    rows = [_row("A dist", flag=flag), _row("B dist", flag=flag)]
    assert compact_items(rows) == rows


@pytest.mark.parametrize("flag", ["OK", "CAUTION", "NOGO", "INCOMPLETE"])
def test_flagged_row_note_is_never_dittoed(flag):
    rows = [_row("A", value="1", flag="INFO"), _row("B", value="2", flag=flag)]
    assert compact_items(rows)[1]["note"] == "no METAR"


def test_checkable_rows_are_never_folded():
    rows = [_row("A x", checkable=True), _row("B x", checkable=True)]
    assert compact_items(rows) == rows


def test_repeated_info_note_prints_once_then_ditto():
    rows = [_row("vis", value="10 km", flag="INFO"), _row("ceiling", value="none", flag="INFO")]
    out = compact_items(rows)
    assert [r["note"] for r in out] == ["no METAR", DITTO]


def test_rows_with_different_values_are_not_folded():
    rows = [_row("vis", value="10 km"), _row("ceiling", value="none")]
    assert len(compact_items(rows)) == 2


def test_drop_removes_named_rows_only():
    rows = [_row("Profile verification", flag="INCOMPLETE"), _row("TOTAL", flag="OK")]
    assert [r["label"] for r in compact_items(rows, ("Profile verification",))] == ["TOTAL"]


def test_join_labels_without_common_suffix():
    assert join_labels(["Pilot", "Aircraft"]) == "Pilot · Aircraft"


def test_join_labels_never_reduces_a_label_to_nothing():
    assert join_labels(["density altitude", "density altitude"]) == (
        "density · density altitude")
