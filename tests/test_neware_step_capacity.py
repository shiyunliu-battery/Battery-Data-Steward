from __future__ import annotations

import json

import pandas as pd
import pytest

import battery_data_steward as bds


def _write_step(
    path,
    *,
    record_mah=None,
    summary_mah=None,
    elapsed=1.75,
    discharge=False,
    summary_column="Capacity(mAh)",
    summary_duration=None,
):
    """Write a 2 A constant-current step. Both clocks agree by construction."""
    test_time = [round(elapsed * n / 7, 6) for n in range(8)]
    origin = pd.Timestamp("2025-08-06 09:00:00")
    mode = "CC DChg" if discharge else "CC Chg"
    data = {
        "DataPoint": range(1, 9),
        "Step Type": [mode] * 8,
        "Time": [f"00:00:{v:09.6f}" for v in test_time],
        "Total Time": [f"00:00:{v:09.6f}" for v in test_time],
        "Date": [(origin + pd.Timedelta(seconds=v)).isoformat(timespec="microseconds") for v in test_time],
        "Current(mA)": [-2000 if discharge else 2000] * 8,
        "Voltage(V)": [3.6] * 8,
    }
    if record_mah is not None:
        data["Capacity(mAh)"] = record_mah
    step = {
        "Cycle Index": [1],
        "Step Index": [1],
        "Step Number": [1],
        "Step Type": [mode],
        "Step Time": [summary_duration or data["Time"][-1]],
        "Oneset Date": [data["Date"][0]],
        "End Date": [data["Date"][-1]],
    }
    if summary_mah is not None:
        step[summary_column] = [summary_mah]
    with pd.ExcelWriter(path) as writer:
        pd.DataFrame(data).to_excel(writer, sheet_name="record", index=False)
        pd.DataFrame(step).to_excel(writer, sheet_name="step", index=False)


@pytest.mark.parametrize("discharge", [True, False])
def test_neware_verifies_each_complete_step_in_declared_units(tmp_path, discharge):
    raw = tmp_path / "units.xlsx"
    capacity = [round(2 * n / 4 / 3.6, 6) for n in range(8)]
    _write_step(raw, record_mah=capacity, summary_mah=capacity[-1], discharge=discharge)
    _, report = bds.read_with_report(raw, cycler="neware")
    check = report.metadata["step_capacity_check"]
    assert check["status"] == "checked"
    comparisons = check["steps"][0]["comparisons"]
    assert {item["source"] for item in comparisons} == {"record", "step"}
    for item in comparisons:
        assert item["integrated_ah"] == pytest.approx(2 * 1.75 / 3600)
        assert item["instrument_ah"] == pytest.approx(capacity[-1] / 1000)


@pytest.mark.parametrize("source", ["record", "step"])
def test_monotonic_but_wrong_timebase_flags_independent_capacity(tmp_path, source):
    raw = tmp_path / "compressed.xlsx"
    capacity = [round(2 * n / 4 / 3.6, 6) for n in range(8)]
    _write_step(
        raw,
        elapsed=1.0,
        record_mah=capacity if source == "record" else None,
        summary_mah=capacity[-1] if source == "step" else None,
    )
    rows, report = bds.read_with_report(raw, cycler="neware")
    assert rows.height == 8
    comparison = report.metadata["step_capacity_check"]["steps"][0]["comparisons"][0]
    assert comparison["source"] == source
    assert comparison["status"] == "mismatch"


def test_missing_instrument_capacity_is_explicitly_unchecked(tmp_path):
    raw = tmp_path / "no-counter.xlsx"
    _write_step(raw)
    _, report = bds.read_with_report(raw, cycler="neware")
    check = report.metadata["step_capacity_check"]
    assert check["status"] == "not_assessable"
    assert "capacity" in check["reason"].lower()


def test_net_discharge_summary_keeps_its_sign_on_charge(tmp_path):
    raw = tmp_path / "net.xlsx"
    expected = 2 * 1.75 / 3.6
    _write_step(raw, summary_column="Net discharge capacity(mAh)", summary_mah=-expected)
    _, report = bds.read_with_report(raw, cycler="neware")
    assert report.metadata["step_capacity_check"]["status"] == "checked"
    _write_step(raw, summary_column="Net discharge capacity(mAh)", summary_mah=expected)
    _, report = bds.read_with_report(raw, cycler="neware")
    comparison = report.metadata["step_capacity_check"]["steps"][0]["comparisons"][0]
    assert comparison["status"] == "mismatch"
    assert comparison["instrument_ah"] == pytest.approx(-expected / 1000)


def test_incomplete_step_compares_counter_delta_only(tmp_path):
    raw = tmp_path / "partial.xlsx"
    # Records cover only 1.75 s of the instrument's four-second step.
    counter = [12.0 + (2 * n / 4 / 3.6) for n in range(8)]
    _write_step(raw, record_mah=counter, summary_mah=2 * 4 / 3.6, summary_duration="00:00:04.000000")
    _, report = bds.read_with_report(raw, cycler="neware")
    result = report.metadata["step_capacity_check"]
    assert result["status"] == "partial"
    assert [c["source"] for c in result["steps"][0]["comparisons"]] == ["record"]
    assert "both endpoints" in result["steps"][0]["unchecked"][0]


def test_stored_zero_counter_does_not_imply_one_ah_uncertainty(tmp_path):
    raw = tmp_path / "zero.xlsx"
    _write_step(raw, record_mah=[0.0] * 8)
    _, report = bds.read_with_report(raw, cycler="neware")
    assert report.metadata["step_capacity_check"]["status"] == "mismatch"


@pytest.mark.parametrize("report_name", [None, "custom.json", "review.html"])
def test_conversion_writes_machine_readable_capacity_mismatch_by_default(tmp_path, report_name):
    raw = tmp_path / "compressed.xlsx"
    _write_step(raw, elapsed=1.0, record_mah=[2 * n / 4 / 3.6 for n in range(8)])
    output = tmp_path / "normalized.csv"
    requested = None if report_name is None else tmp_path / report_name
    report = bds.convert(raw, output, report_path=requested, metadata={"step_capacity_check": "overwrite"})
    assert output.exists()
    assert report.cycler == "neware"
    expected_json = (
        requested if report_name == "custom.json" else tmp_path / "normalized.csv.conversion-report.json"
    )
    saved = json.loads(expected_json.read_text(encoding="utf-8"))
    assert saved["metadata"]["report_outputs"]["json"] == str(expected_json)
    check = saved["metadata"]["step_capacity_check"]
    assert check["status"] == "mismatch"
    assert check["record_column"] == "DataPoint"
    step = check["steps"][0]
    assert step["status"] == "mismatch"
    assert (step["first_row"], step["last_row"], step["first_record"], step["last_record"]) == (
        0,
        7,
        "1",
        "8",
    )
    comparison = step["comparisons"][0]
    assert comparison["difference_ah"] == pytest.approx(
        comparison["integrated_ah"] - comparison["instrument_ah"]
    )
    assert abs(comparison["difference_ah"]) > comparison["tolerance_ah"]
