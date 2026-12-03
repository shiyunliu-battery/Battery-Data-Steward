"""NEWARE record clocks and step identities must describe the same physical run."""

from __future__ import annotations

from itertools import pairwise

import pytest

import bds
from battery_data_steward.exceptions import UnsupportedFormatError


def _workbook(path, *, elapsed, step, wall=None, types=None, summary=None):
    pd = pytest.importorskip("pandas")
    count = len(step)
    records = {
        "DataPoint": range(1, count + 1),
        "Total Time(s)": elapsed,
        "Step Time": step,
        "Step Type": types or ["CC Chg"] * count,
        "Current(A)": [2.0] * count,
        "Voltage(V)": [3.5] * count,
    }
    if wall is not None:
        records["Date"] = [
            (pd.Timestamp("2025-10-26 01:00:00") + pd.Timedelta(seconds=t)).isoformat() for t in wall
        ]
    with pd.ExcelWriter(path) as writer:
        pd.DataFrame(records).to_excel(writer, sheet_name="record", index=False)
        if summary:
            pd.DataFrame(summary).to_excel(writer, sheet_name="step", index=False)
    return path


@pytest.mark.parametrize("elapsed", [[0] * 8, [0] * 4 + [1] * 4, [0, 0.25, None, 0.75, 1, 1.25, 1.5, 1.75]])
def test_bad_elapsed_clock_does_not_change_integrated_charge(tmp_path, elapsed):
    expected = [i / 4 for i in range(8)]
    path = _workbook(tmp_path / "charge.xlsx", elapsed=elapsed, step=expected, wall=expected)
    records, report = bds.read_with_report(path, cycler="neware")
    times = records["test_time_s"].to_list()
    assert times == pytest.approx(expected)
    charge_mah = sum(
        0.5 * (a + b) * (end - start) / 3.6
        for (a, b), (start, end) in zip(pairwise(records["current_a"]), pairwise(times), strict=True)
    )
    assert charge_mah == pytest.approx(0.97222222)
    assert report.metadata["test_time_source"] == "Date"
    assert any("Total Time(s)" in message for message in report.warnings)


def test_equal_elapsed_and_date_within_one_step_use_step_time(tmp_path):
    path = _workbook(tmp_path / "step.xlsx", elapsed=[0, 0, 0], step=[0, 0.1, 0.2], wall=[0, 0, 0])
    rows, report = bds.read_with_report(path, cycler="neware")
    assert rows["test_time_s"].to_list() == pytest.approx([0, 0.1, 0.2])
    assert report.metadata["test_time_source"] == "Step Time"


def test_disagreement_without_a_resolving_clock_is_an_error(tmp_path):
    path = _workbook(tmp_path / "conflict.xlsx", elapsed=[0, 1, 2], step=[0, 5, 10], wall=[0, 20, 40])
    with pytest.raises(UnsupportedFormatError, match="clock"):
        bds.read_with_report(path, cycler="neware")


def test_no_valid_clock_cannot_manufacture_sample_times(tmp_path):
    path = _workbook(tmp_path / "frozen.xlsx", elapsed=[0, 0, 0], step=[0, 0, 0])
    with pytest.raises(UnsupportedFormatError, match="clock"):
        bds.read_with_report(path, cycler="neware")


def test_cold_start_wall_clock_jump_does_not_extend_the_discharge(tmp_path):
    path = _workbook(
        tmp_path / "0006.xlsx",
        elapsed=[0, 30, 30, 30.05, 30.09, 30.11],
        step=[0, 30, 0, 0.05, 0.09, 0.11],
        wall=[0, 30, 30, 30, 95, 95],
        types=["Rest"] * 2 + ["CC DChg"] * 4,
    )
    rows, report = bds.read_with_report(path, cycler="neware")
    assert rows["test_time_s"][-1] == pytest.approx(30.11)
    assert any("Date" in message and "disagree" in message for message in report.warnings)


def _repeated_hour(tmp_path):
    sequence = ["CC Chg", "Rest"] * 2
    start = "2025-10-26 01:00:0"
    return _workbook(
        tmp_path / "repeated-hour.xlsx",
        elapsed=range(8),
        step=[0, 1] * 4,
        wall=[0, 1, 2, 3] * 2,
        types=["CC Chg", "CC Chg", "Rest", "Rest"] * 2,
        summary={
            "Cycle Index": [1, 1, 2, 2],
            "Step Index": [1, 2, 1, 2],
            "Step Number": [1, 2, 1, 2],
            "Step Type": sequence,
            "Oneset Date": [start + s for s in "0202"],
            "End Date": [start + s for s in "1313"],
            "Step Time": ["00:00:01"] * 4,
        },
    )


def test_repeated_hour_preserves_both_cycles_and_the_step_sheet_duration(tmp_path):
    rows, report = bds.read_with_report(_repeated_hour(tmp_path), cycler="neware")
    assert rows["cycle_index"].to_list() == [1] * 4 + [2] * 4
    assert report.metadata["step_context_alignment"] == "order"
    assert report.metadata["neware_step_duration_record_count"] == 8
    assert report.metadata["neware_step_duration_record_column"] == "DataPoint"
    assert report.metadata["neware_step_durations"] == [
        {
            "first_row": 2 * k,
            "last_row": 2 * k + 1,
            "duration_s": 1.0,
            "first_record": 2 * k + 1,
            "last_record": 2 * k + 2,
        }
        for k in range(4)
    ]


def test_date_fallback_cannot_assign_eight_rows_to_only_two_steps(tmp_path):
    from openpyxl import load_workbook

    path = _repeated_hour(tmp_path)
    book = load_workbook(path)
    del_column = next(cell.column for cell in book["record"][1] if cell.value == "Step Time")
    book["record"].delete_cols(del_column)
    book.save(path)
    rows, report = bds.read_with_report(path, cycler="neware")
    assert report.metadata["step_context_alignment"] == "refused"
    assert "cycle_index" not in rows.columns or rows["cycle_index"].null_count() == 8


def test_step_duration_sum_needs_global_support_between_runs(tmp_path):
    path = _repeated_hour(tmp_path)
    import openpyxl

    book = openpyxl.load_workbook(path)
    sheet = book["record"]
    for cell in list(sheet[1])[::-1]:
        if cell.value in {"Total Time(s)", "Date"}:
            sheet.delete_cols(cell.column)
    # Keep the worksheet clock monotonic so ordering can be established without wall times.
    starts = ["2025-10-26 01:00:0" + str(i) for i in (0, 2, 4, 6)]
    for i, text in enumerate(starts, start=2):
        book["step"].cell(i, 5, text)
        book["step"].cell(i, 6, text[:-1] + str(int(text[-1]) + 1))
    book.save(path)
    with pytest.raises(UnsupportedFormatError, match="inter-step"):
        bds.read_with_report(path, cycler="neware")


@pytest.mark.parametrize("strict", [True, False])
def test_auto_detection_preserves_a_native_clock_refusal(tmp_path, strict):
    path = _workbook(tmp_path / "ambiguous.xlsx", elapsed=[0, 1, 2], step=[0, 5, 10], wall=[0, 20, 40])
    with pytest.raises(UnsupportedFormatError, match=r"record clocks.*disagree"):
        bds.read_with_report(path, strict=strict, keep_raw=True, current_sign_check="adjacent")
