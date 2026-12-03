"""NEWARE BTS record exports headed Step Name / Record Number / Record Time(h:min:s.ms) (.xls).

The fixture keeps 50 consecutive rows (records 14926-14975: the end of a 2 h rest and the start of a
0.8 A discharge) of the `record` sheet of ``10℃/300N/0.5C/Battery No.3.xls`` from "Li-ion battery
charge/discharge test data under multi-application scenarios", Mendeley Data,
doi:10.17632/dszd9mmd5j.1, CC BY 4.0 (Battery Data Commons bdc_000070). Headers, values and cell
number formats are unchanged; no other rows or sheets are kept.

In these rows the whole-test clock (Absolute Time) has 1 s resolution: records 14936/14937 (the step
boundary) and 14938/14939 share a second. The step clock resolves them: 14938 is 0.8 s and 14939 1.0 s
into the discharge.
"""

from __future__ import annotations

from pathlib import Path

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
    # the whole-test clock keeps its recorded 1 s precision and its ties
    assert rows["test_time_s"].to_list() == [10.0, 10.0, 11.0, 11.0, 12.0]
    assert rows["Source Time Tie"].to_list() == [False, True, False, True, False]
    assert report.metadata["test_time_source"] == "Absolute Time"


def test_step_name_gives_the_capacity_direction(read):
    df, _ = read
    rest = df.filter(df["NEWARE Step Type"] == "搁置")
    discharge = df.filter(df["NEWARE Step Type"] == "恒流放电")
    assert rest["discharge_capacity_ah"].max() == 0.0
    assert (discharge["current_a"] < 0).all()
    # the instrument counter (mAh, written to 0.1 mAh) as a discharge accumulator in Ah
    assert discharge["discharge_capacity_ah"][-1] == pytest.approx(0.0082)
    assert "charge_capacity_ah" not in df.columns or df["charge_capacity_ah"].max() == 0.0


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
    assert (ties["within_step"], ties["at_step_boundary"]) == (1, 1)
    assert ties["record_column"] == "Record Number"


def test_an_xls_without_information_sheets_has_an_empty_source_context(read):
    _, report = read
    context = report.metadata["source_context"]
    assert [(f["role"], f["sheets"]) for f in context["files"]] == [("main", ["record"])]
    assert context["information"] == [] and context["tables"] == [] and context["clock_offsets"] == []
