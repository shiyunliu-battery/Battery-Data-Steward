from pathlib import Path

import polars as pl
import pytest

import bds

EXCERPT = Path(__file__).parent / "fixtures" / "nebula" / "bts-hppc-pulse-excerpt.xlsx"


def test_nebula_workbook_is_detected_and_reads_the_record_layer():
    assert bds.detect(EXCERPT).cycler == "nebula"
    assert bds.detect_kind(EXCERPT).kind == "timeseries"

    _data, report = bds.read_with_report(EXCERPT)

    assert report.validation.valid
    assert report.metadata["selected_sheets"] == ["记录层"]
    assert report.metadata["source_context"]["test"]["设备"] == "L20356"
    assert report.metadata["source_context"]["information"][0] == "导出方案:default"
    source = {item.column: item.source for item in report.provenance}
    assert source["test_time_s"] == "连续时间(h:min:s.ms)"
    assert source["step_time_s"] == "相对时间(h:min:s.ms)"


def test_step_counters_agree_with_the_step_layer_and_discharge_is_a_magnitude():
    data, report = bds.read_with_report(EXCERPT)

    check = report.metadata["nebula"]["step_capacity_check"]
    assert check["steps_compared"] == 4
    assert check["steps_over_resolution"] == 0
    pulse = data.filter(pl.col("discharge_capacity_ah") > 0)
    assert pulse["current_a"].max() < 0
    assert pulse["discharge_capacity_ah"].max() == pytest.approx(5.8386)
    assert "source_capacity_ah" not in data.columns


ENGLISH = Path(__file__).parent / "fixtures" / "nebula" / "bts-english-cv-excerpt.xlsx"


def test_english_export_reads_the_same_layout():
    assert bds.detect(ENGLISH).cycler == "nebula"
    assert bds.detect_kind(ENGLISH).reason == "Nebula BTS export detected"

    data, report = bds.read_with_report(ENGLISH)

    assert report.validation.valid
    assert report.metadata["selected_sheets"] == ["Record layer"]
    assert report.metadata["sheet_name"] == "Record layer"
    assert report.metadata["source_context"]["test"]["Step file"] == "SOC adjustment"
    assert report.metadata["nebula"]["step_capacity_check"]["steps_compared"] == 1
    assert report.metadata["nebula"]["step_capacity_check"]["steps_over_resolution"] == 0
    assert data["current_a"].min() == pytest.approx(11.3982)  # constant-voltage charge to 11.4 A
    assert data["charge_capacity_ah"].max() == pytest.approx(3.4894)
    assert data["discharge_capacity_ah"].max() == 0
