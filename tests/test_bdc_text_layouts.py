from pathlib import Path

import pytest

import bds

FIXTURES = Path(__file__).parent / "fixtures" / "bdc_text"


@pytest.mark.parametrize(
    ("filename", "frequency", "real", "imaginary"),
    [
        ("bdc_000046.txt", 100007.0, 0.876235, 0.036885),
        ("bdc_000080.txt", 1000.0, 0.23833, -0.046085),
    ],
)
def test_named_eis_text_layouts(filename, frequency, real, imaginary):
    path = FIXTURES / filename
    assert bds.detect_kind(path).kind == "eis"
    frame = bds.read_eis(path)
    row = frame.filter(frame["Frequency_Hz"] == frequency).row(0, named=True)
    assert row["Zre_exp_Ohm"] == pytest.approx(real)
    assert row["Zim_exp_Ohm"] == pytest.approx(imaginary)
    assert bds.validate_eis(frame).valid


def test_inline_measurement_units_and_comma_clock():
    path = FIXTURES / "bdc_000397.csv"
    assert bds.detect_kind(path).kind == "timeseries"
    frame, report = bds.read_with_report(path)
    assert report.validation.valid
    assert frame.height == 5
    assert frame["test_time_s"].head(3).to_list() == pytest.approx([0.0, 0.484, 0.973])
    assert frame["voltage_v"][0] == pytest.approx(4.53)
    assert frame["current_a"][0] == pytest.approx(34.9)
    assert {p.column: p.source_unit for p in report.provenance}["voltage_v"] == "V"


@pytest.mark.parametrize("profile", [None, {"columns": {"date_time": "time"}}])
def test_calendar_clock_is_not_used_as_a_duration(profile):
    frame, report = bds.read_with_report(FIXTURES / "bdc_000435.csv", profile=profile)
    assert report.validation.valid
    assert frame["date_time"][0] == "2026-11-07 11:35:48"
    assert frame["test_time_s"].head(3).to_list() == [0.0, 1.0, 2.0]
    assert frame["voltage_v"][0] == pytest.approx(42.847)
    assert next(p for p in report.provenance if p.column == "test_time_s").source == "unix_time_s"
