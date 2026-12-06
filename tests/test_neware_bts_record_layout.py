"""NEWARE BTS record exports headed Step Name / Record Number / Record Time(h:min:s.ms) (.xls).

The fixture keeps 50 consecutive rows (records 14926-14975: the end of a 2 h rest and the start of a
0.8 A discharge) of the `record` sheet of ``10℃/300N/0.5C/Battery No.3.xls`` from "Li-ion battery
charge/discharge test data under multi-application scenarios", Mendeley Data,
doi:10.17632/dszd9mmd5j.1, CC BY 4.0 (Battery Data Commons bdc_000070). Headers, values and cell
number formats are unchanged; no other rows or sheets are kept.

The wall-clock jump fixture keeps records 5799 to 5805 of
``25℃/500N/2C/Battery No.1.xls`` from the same archive, with the original
headers, cell values and number formats.

In these rows the whole-test clock (Absolute Time) has 1 s resolution: records 14936/14937 (the step
boundary) and 14938/14939 share a second. The step clock resolves them: 14938 is 0.8 s and 14939 1.0 s
into the discharge.
"""

from __future__ import annotations

import json
from pathlib import Path

import polars as pl
import pytest

import bds

pytest.importorskip("xlrd")

FIXTURE = Path(__file__).parent / "fixtures" / "neware" / "bts_record_step_name.xls"


@pytest.fixture(scope="module")
def read():
    return bds.read_with_report(FIXTURE, cycler="neware")


def test_step_name_record_number_and_record_time_are_read(read):
    df, report = read
    assert df.height == 50
    assert df["record_index"].to_list() == list(range(14926, 14976))
    assert df["NEWARE Step Type"].unique(maintain_order=True).to_list() == ["搁置", "恒流放电"]
    rows = df.filter(df["record_index"].is_between(14936, 14940))
    assert rows["step_time_s"].to_list() == [7200.0, 0.0, 0.8, 1.0, 2.0]
    assert rows["test_time_s"].to_list() == [10.0, 10.0, 10.8, 11.0, 12.0]
    assert rows["Source Time Tie"].to_list() == [False, True, False, False, False]
    assert report.metadata["test_time_source"] == "BDS test_time_s"
    clocks = report.metadata["derived_clock_columns"]
    assert clocks["BDS test_time_s"]["source_columns"] == ["Record Time(h:min:s.ms)", "Absolute Time"]
    assert clocks["Source Time Tie"]["source_columns"] == clocks["BDS test_time_s"]["source_columns"]
    assert next(item.source for item in report.provenance if item.column == "test_time_s") == (
        "Record Time(h:min:s.ms)|Absolute Time"
    )


def test_step_name_gives_the_capacity_direction(read):
    df, _ = read
    rest = df.filter(df["NEWARE Step Type"] == "搁置")
    discharge = df.filter(df["NEWARE Step Type"] == "恒流放电")
    assert rest["discharge_capacity_ah"].max() == 0.0
    assert (discharge["current_a"] < 0).all()
    # the instrument counter (mAh, written to 0.1 mAh) as a discharge accumulator in Ah
    assert discharge["discharge_capacity_ah"][-1] == pytest.approx(0.0082)
    assert df["charge_capacity_ah"].null_count() == df.height


def test_charge_only_file_keeps_an_empty_discharge_column():
    path = FIXTURE.with_name("bts_record_step_name_no_tie.xls")
    df, report = bds.read_with_report(path, cycler="neware")
    assert (df.height, df["charge_capacity_ah"][-1]) == (20, pytest.approx(0.0042))
    assert df["discharge_capacity_ah"].null_count() == df.height
    assert report.validation.valid


def test_capacity_check_uses_the_finer_step_clock(read):
    _, report = read
    check = report.metadata["step_capacity_check"]
    assert check["status"] == "checked"
    assert check["time_column"] == "Record Time(h:min:s.ms)"
    discharge = check["steps"][1]["comparisons"][0]
    assert discharge["status"] == "checked"
    assert discharge["instrument_ah"] == pytest.approx(0.0082)
    assert discharge["integrated_ah"] == pytest.approx(0.00822, abs=1e-5)
    # the 0.0 cell format declares 0.1 mAh steps: the tolerance covers one quantum
    assert discharge["tolerance_ah"] == pytest.approx(0.0001, rel=0.05)
    assert any("Record Time(h:min:s.ms) provides finer timing" in w for w in report.warnings)
    ties = report.metadata["neware_timestamp_ties"]
    assert (ties["within_step"], ties["at_step_boundary"]) == (0, 1)
    assert ties["record_column"] == "Record Number"


def test_an_xls_without_information_sheets_has_an_empty_source_context(read):
    _, report = read
    context = report.metadata["source_context"]
    assert [(f["role"], f["sheets"]) for f in context["files"]] == [("main", ["record"])]
    assert context["information"] == [] and context["tables"] == [] and context["clock_offsets"] == []


def test_step_boundary_has_wall_evidence_only(read):
    _, report = read
    timing = report.metadata["neware_record_timing"]
    assert timing["within_step_time_column"] == "Record Time(h:min:s.ms)"
    assert timing["step_disagreements"] == []
    (boundary,) = timing["unverified_step_boundaries"]
    assert (boundary["first_record"], boundary["last_record"]) == ("14936", "14937")
    assert boundary["wall_interval_s"] == 0.0
    assert (boundary["first_step_time"], boundary["last_step_time"]) == ("2:00:00.000", "0:00:00.000")


def test_legacy_detail_excel_serials_and_step_reset(tmp_path):
    from openpyxl import Workbook

    # Four consecutive bdc_000262 Detail records at the reset, https://doi.org/10.17632/v36y3kd8zg.1
    path = tmp_path / "detail.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Detail_84_1_4"
    sheet.append(
        ["记录序号", "状态", "循环", "步次", "电流(A)", "电压(V)", "相对时间(h:min:s.ms)", "绝对时间"]
    )
    sheet.append([600, "搁置", 1, 1, 0, 2.9671, "0:09:59.000", 43666.41208333333])
    sheet.append([601, "搁置", 1, 1, 0, 2.9671, "0:10:00.000", 43666.41209490741])
    sheet.append([602, "恒流恒压充电", 1, 2, 1.4512, 3.0366, "0:00:00.000", 43666.41209490741])
    sheet.append([603, "恒流恒压充电", 1, 2, 1.4505, 3.1259, "0:00:01.000", 43666.41210648148])
    workbook.save(path)

    df, report = bds.read_with_report(path)
    assert df["record_index"].to_list() == [600, 601, 602, 603]
    assert df["step_time_s"].to_list() == [599.0, 600.0, 0.0, 1.0]
    assert df["test_time_s"].to_list() == [0.0, 1.0, 1.0, 2.0]
    assert df["Source Wall Time"][1] == df["Source Wall Time"][2] == 43666.41209490741
    assert df["date_time"][1] == "2019-07-20 09:53:25"
    assert report.metadata["neware_wall_time_encoding"]["type"] == "excel_serial_date"


@pytest.mark.parametrize(("strict", "format"), [(True, "csv"), (False, "parquet")])
def test_wall_clock_jump_is_reported_and_step_time_is_used(tmp_path, strict, format):
    source = FIXTURE.with_name("bts_record_wall_clock_jump.xls")
    target = tmp_path / f"result.{format}"
    report = bds.convert(
        source, target, format=format, strict=strict, metadata={"neware_record_timing": "user value"}
    )
    exported = pl.read_csv(target) if format == "csv" else pl.read_parquet(target)
    assert report.cycler == "neware" and report.validation.valid
    assert exported["Record Index"].to_list() == list(range(5799, 5806))
    assert exported["Test Time (s)"].to_list() == list(range(7))
    assert exported["Step Time (s)"].to_list() == list(range(2732, 2739))
    assert exported["Source Wall Time"].to_list()[2:4] == ["2023-09-08 14:24:51", "2023-09-08 14:24:56"]
    assert exported["Source Step Time"].to_list()[2:4] == ["0:45:34.000", "0:45:35.000"]
    sidecar = target.with_name(f"{target.name}.conversion-report.json")
    metadata = json.loads(sidecar.read_text(encoding="utf-8"))["metadata"]
    timing = metadata["neware_record_timing"]
    assert timing["wall_time_column"] == "Absolute Time"
    assert timing["test_time_column"] == "BDS test_time_s"
    assert timing["analysis_interval_sources"] == {
        "within_steps": "Record Time(h:min:s.ms)",
        "step_boundaries": "Absolute Time",
    }
    assert timing["within_step_time_column"] == metadata["step_capacity_check"]["time_column"]
    assert timing["unverified_step_boundaries"] == []
    (affected,) = timing["step_disagreements"]
    assert affected["offset_span_s"] == 4.0
    (jump,) = affected["interval_disagreements"]
    assert (jump["first_record"], jump["last_record"]) == ("5801", "5802")
    assert (jump["wall_interval_s"], jump["step_interval_s"], jump["wall_minus_step_s"]) == (5.0, 1.0, 4.0)
    assert jump["last_wall_time"] == "2023-09-08 14:24:56"
    assert jump["last_step_time"] == "0:45:35.000"
    assert metadata["step_capacity_check"]["steps"][0]["timed_intervals"] == 6
