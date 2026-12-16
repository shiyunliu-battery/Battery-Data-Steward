"""NEWARE record clocks and step identities must describe the same physical run."""

from __future__ import annotations

import datetime as dt
import json
from itertools import pairwise

import polars as pl
import pytest

import bds
from battery_data_steward.adapters.neware import _duration_to_seconds
from battery_data_steward.exceptions import UnsupportedFormatError


def _workbook(path, *, elapsed, step, wall=None, types=None, summary=None, capacity_mah=None):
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
    if capacity_mah is not None:
        records["Capacity(mAh)"] = capacity_mah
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


@pytest.mark.parametrize("with_counter", [False, True])
def test_finer_wall_and_step_clocks_resolve_monotonic_rounded_elapsed(tmp_path, with_counter):
    expected = [0, 0.6, 1.6, 2.6]
    path = _workbook(
        tmp_path / "rounded-elapsed.xlsx",
        elapsed=[0, 1, 2, 3],
        step=expected,
        wall=expected,
        capacity_mah=[2 * seconds / 3.6 for seconds in expected] if with_counter else None,
    )
    rows, report = bds.read_with_report(path)
    assert rows["test_time_s"].to_list() == pytest.approx(expected)
    assert report.metadata["test_time_source"] == "Date"
    assert any("finer" in warning and "Step Time" in warning for warning in report.warnings)
    if with_counter:
        check = report.metadata["step_capacity_check"]
        assert check["status"] == "checked"
        assert check["steps"][0]["comparisons"][0]["integrated_ah"] == pytest.approx(2 * 2.6 / 3600)


@pytest.mark.parametrize("step", [[0, 1, 2, 3], [0, 0.9, 1.9, 2.9], [0] * 4])
def test_finer_wall_clock_without_matching_fine_step_time_keeps_elapsed(tmp_path, step):
    path = _workbook(
        tmp_path / "uncorroborated-wall.xlsx",
        elapsed=[0, 1, 2, 3],
        step=step,
        wall=[0, 0.6, 1.6, 2.6],
    )
    rows, report = bds.read_with_report(path, cycler="neware")
    assert rows["test_time_s"].to_list() == [0, 1, 2, 3]
    assert report.metadata["test_time_source"] == "Total Time(s)"


def test_finer_wall_clock_preserves_observed_inter_step_gap(tmp_path):
    wall = [0, 0.6, 1.6, 3.6, 10.2, 10.8, 11.8, 13.8]
    path = _workbook(
        tmp_path / "two-steps.xlsx",
        elapsed=[0, 1, 2, 4, 10, 11, 12, 14],
        step=[0, 0.6, 1.6, 3.6] * 2,
        wall=wall,
        types=["CC Chg"] * 4 + ["Rest"] * 4,
    )
    rows, report = bds.read_with_report(path, cycler="neware")
    assert rows["test_time_s"].to_list() == pytest.approx(wall)
    assert report.metadata["test_time_source"] == "Date"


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


@pytest.mark.parametrize("strict", [True, False])
def test_terminal_time_tie_keeps_samples_and_supplements_once(tmp_path, strict):
    recorded_time = [0, 1, 2, 3, 3]
    capacity = [2 * t / 3.6 for t in [0, 1, 2, 3, 3.1]]
    path = _workbook(
        tmp_path / "terminal-tie.xlsx",
        elapsed=recorded_time,
        step=recorded_time,
        wall=recorded_time,
        capacity_mah=capacity,
    )
    rows, report = bds.read_with_report(path, strict=strict, repair_policy="repair")
    assert rows["record_index"].to_list() == [1, 2, 3, 4, 5]
    assert rows["test_time_s"].to_list() == recorded_time
    assert rows["Source Elapsed Time"].to_list() == recorded_time
    assert rows["Source Time Tie"].to_list() == [False, False, False, False, True]
    assert report.validation.valid
    check = report.metadata["step_capacity_check"]
    assert check["status"] == "counter_assisted"
    comparison = check["steps"][0]["comparisons"][0]
    assert comparison["integrated_ah"] == pytest.approx(2 * 3 / 3600)
    assert comparison["instrument_timed_ah"] == pytest.approx(2 * 3 / 3600)
    assert comparison["counter_supplement_ah"] == pytest.approx(2 * 0.1 / 3600)
    assert comparison["combined_ah"] == pytest.approx(2 * 3.1 / 3600)
    assert comparison["counter_intervals"][0]["last_record"] == "5"
    output = tmp_path / "converted.parquet"
    bds.convert(path, output, format="parquet", strict=strict)
    exported = pl.read_parquet(output)
    assert exported["Test Time (s)"].to_list() == recorded_time
    assert exported["Source Wall Time"][-1] == "2025-10-26T01:00:03"
    assert exported["Source Time Tie"].to_list() == [False, False, False, False, True]
    sidecar = output.with_suffix(".parquet.conversion-report.json")
    report_json = json.loads(sidecar.read_text(encoding="utf-8"))
    assert report_json["metadata"]["neware_timestamp_ties"]["pairs"] == [
        {
            "first_row": 3,
            "last_row": 4,
            "first_record": "4",
            "last_record": "5",
            "at_step_boundary": False,
            "elapsed_s": 3.0,
        }
    ]


@pytest.mark.parametrize("strict", [True, False])
def test_repeated_interior_ties_cannot_add_to_the_same_rounded_second_twice(tmp_path, strict):
    time = [i // 2 for i in range(121)]
    path = _workbook(
        tmp_path / "rounded.xlsx",
        elapsed=time,
        step=time,
        wall=time,
        capacity_mah=[2 * (i / 2) / 3.6 for i in range(121)],
    )
    rows, report = bds.read_with_report(path, strict=strict)
    assert rows["test_time_s"].to_list() == time
    assert report.metadata["neware_timestamp_ties"]["within_step"] == 60
    step = report.metadata["step_capacity_check"]["steps"][0]
    comparison = step["comparisons"][0]
    assert step["timed_intervals"] == 0
    assert comparison["status"] == "counter_only"
    assert comparison["combined_ah"] == pytest.approx(2 * 60 / 3600)
    # no step has a timed interval, so the file is counter_only, not counter_assisted (#38)
    assert step["status"] == "counter_only"
    assert report.metadata["step_capacity_check"]["status"] == "counter_only"
    assert report.metadata["step_capacity_check"]["checked_steps"] == 0


@pytest.mark.parametrize("counter", [None, [0, 0.5, 0.1], [0, 0.5, 50]])
def test_missing_reset_or_incompatible_counter_leaves_tie_unresolved(tmp_path, counter):
    time = [0, 1, 1]
    path = _workbook(tmp_path / "unresolved.xlsx", elapsed=time, step=time, wall=time, capacity_mah=counter)
    rows, report = bds.read_with_report(path)
    assert rows["Source Time Tie"].to_list() == [False, False, True]
    check = report.metadata["step_capacity_check"]
    assert check["status"] == "not_assessable"
    assert not any(step["comparisons"] for step in check["steps"])


@pytest.mark.parametrize("strict", [True, False])
def test_auto_read_flags_only_the_mismatched_step(tmp_path, strict):
    # The second step's counter overstates the charge by 2 mAh.
    clock = list(range(8))
    capacities = [2 * i / 3.6 for i in range(4)] + [0, 2 / 3.6 + 2, 4 / 3.6 + 2, 6 / 3.6 + 2]
    path = _workbook(
        tmp_path / "step-mismatch.xlsx",
        elapsed=clock,
        wall=clock,
        step=list(range(4)) * 2,
        types=["CC Chg"] * 4 + ["CV Chg"] * 4,
        capacity_mah=capacities,
    )
    rows, report = bds.read_with_report(path, strict=strict)
    assert len(rows) == 8
    assert report.cycler == "neware"
    check = report.metadata["step_capacity_check"]
    assert check["status"] == "mismatch"
    assert [item["status"] for item in check["steps"]] == ["checked", "mismatch"]
    assert any("capacity mismatch in step occurrence 2" in warning for warning in report.warnings)


@pytest.mark.parametrize("strict", [True, False])
def test_unresolved_backward_timestamps_still_refuse(tmp_path, strict):
    time = [0, 2, 1, 3]
    path = _workbook(tmp_path / "backward.xlsx", elapsed=time, step=time, wall=time)
    with pytest.raises(UnsupportedFormatError, match="backward timestamp"):
        bds.read_with_report(path, strict=strict)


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


_START = dt.datetime(2024, 2, 29, 9, 20, 29)
_DAY = 86400
_E1900, _E1904 = dt.datetime(1899, 12, 30), dt.datetime(1904, 1, 1)
_COLUMNS = ["DataPoint", "Date", "Time", "Total Time", "Cycle Index", "Step Index"]
_COLUMNS = [*_COLUMNS, "Current(A)", "Voltage(V)"]
_LONG = [0, 82800, 90000, 2 * _DAY, 2 * _DAY + 3600, 2 * _DAY + 7200]


def _duration_workbook(path, elapsed, *, wall=None, epoch=None):
    """Synthetic record sheet with Excel duration cells (mmss.0) in Time and Total Time; three rows a step."""
    from openpyxl import Workbook

    book = Workbook()
    if epoch is not None:
        book.epoch = epoch
    sheet = book.active
    sheet.title = "record"
    sheet.append(_COLUMNS)
    wall = elapsed if wall is None else wall
    for index, seconds in enumerate(elapsed):
        step_time = dt.timedelta(seconds=seconds - elapsed[index - index % 3])
        stamp = _START + dt.timedelta(seconds=wall[index])
        total = dt.timedelta(seconds=seconds)
        sheet.append([index + 1, stamp, step_time, total, 1, index // 3 + 1, 1.0, 3.5])
        for column in (3, 4):
            sheet.cell(row=index + 2, column=column).number_format = "mmss.0"
    book.save(path)
    return path


@pytest.mark.parametrize(
    ("value", "epoch", "expected"),
    [
        (dt.time(8, 40, 31, 500000), None, 31231.5),
        ("01:08:40:31.5", None, 117631.5),
        (dt.timedelta(days=1, hours=8, minutes=40, seconds=31.5), None, 117631.5),
        (dt.datetime(1900, 1, 1, 8, 40, 31, 500000), _E1900, 117631.5),
        (dt.datetime(1900, 2, 27, 23, 59, 59), _E1900, 59 * _DAY - 1),
        (dt.datetime(1900, 3, 2), _E1900, 62 * _DAY),
        (dt.datetime(1904, 1, 2, 8, 40, 31, 500000), _E1904, 117631.5),
        (dt.datetime(1900, 2, 28, 12), _E1900, None),
        (dt.datetime(1899, 12, 29), _E1900, None),
        (dt.datetime(1900, 1, 1, 8, 40, 31, 500000), None, None),
    ],
)
def test_excel_duration_cells_convert_by_type_and_epoch(value, epoch, expected):
    # 1900-02-28 holds serials 59.x and 60.x; an unknown epoch and dates before 1900 are not guessed either
    assert _duration_to_seconds(value, epoch) == expected


def test_total_time_past_24_hours_is_read_as_elapsed_seconds(tmp_path):
    rows, report = bds.read_with_report(_duration_workbook(tmp_path / "past-24h.xlsx", _LONG))
    assert rows["test_time_s"].to_list() == pytest.approx(_LONG)
    assert rows["step_time_s"].to_list() == pytest.approx([0, 82800, 90000, 0, 3600, 7200])
    assert report.metadata["test_time_source"] == "Total Time"
    assert report.metadata["neware_clock_checks"]["Total Time"]["tick_s"] == 1.0
    assert rows["Source Elapsed Time"].to_list() == [
        "00:00:00",
        "23:00:00",
        "1900-01-01 01:00:00",
        "1900-01-02 00:00:00",
        "1900-01-02 01:00:00",
        "1900-01-02 02:00:00",
    ]
    assert rows["Source Step Time"].to_list()[1:4] == ["23:00:00", "1900-01-01 01:00:00", "00:00:00"]


def test_total_time_past_60_days_uses_the_post_phantom_day_epoch(tmp_path):
    elapsed = [day * _DAY + hour * 3600 for day in (0, 58, 62) for hour in (0, 1, 2)]
    rows, report = bds.read_with_report(_duration_workbook(tmp_path / "past-60d.xlsx", elapsed))
    assert rows["test_time_s"].to_list() == pytest.approx(elapsed)
    assert report.metadata["test_time_source"] == "Total Time"


def test_ambiguous_phantom_day_is_not_guessed(tmp_path):
    elapsed = [day * _DAY + hour * 3600 for day in (0, 59.5) for hour in (0, 1, 2)]
    rows, report = bds.read_with_report(_duration_workbook(tmp_path / "phantom.xlsx", elapsed))
    assert report.metadata["test_time_source"] == "Date"
    assert rows["test_time_s"].to_list() == pytest.approx(elapsed)
    assert any("Total Time clock: missing or non-finite" in message for message in report.warnings)


def test_backward_wall_clock_is_reported_when_total_time_is_usable(tmp_path):
    wall = [0, 82800, 90000, 2 * _DAY, 2 * _DAY - 2, 2 * _DAY + 7200]
    rows, report = bds.read_with_report(_duration_workbook(tmp_path / "backward.xlsx", _LONG, wall=wall))
    assert rows["test_time_s"].to_list() == pytest.approx(_LONG)
    assert report.metadata["test_time_source"] == "Total Time"
    assert any("Date clock: backward timestamp" in message for message in report.warnings)


def test_1904_workbook_durations_use_the_workbook_epoch(tmp_path):
    path = _duration_workbook(tmp_path / "mac.xlsx", _LONG, epoch=dt.datetime(1904, 1, 1))
    rows, report = bds.read_with_report(path)
    assert rows["test_time_s"].to_list() == pytest.approx(_LONG)
    assert report.metadata["test_time_source"] == "Total Time"
