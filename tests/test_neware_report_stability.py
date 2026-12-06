"""How a NEWARE record workbook reports what it could check, and which columns it exports (#38).

The fixtures are consecutive rows cut from public exports, with headers, values and cell number
formats unchanged:

- ``record_capacity_cutoff_tie.xlsx``: records 7940-7950 of the ``record`` sheet of
  ``HPPC-DSSL.xlsx``, San Diego State University, Zenodo 22648518, CC BY 4.0 (Battery Data Commons
  bdc_000393). Step 7 (CC discharge to 0.365 Ah) ends with two records in the same second, written as
  the capacity cut-off is reached; a rest follows.
- ``record_drive_cycle_after_charge.xlsx``: records 4775-4787 and 8378-8410 of ``US06-DSSL.xlsx``
  from the same record: the end of the CCCV charge (its last two records share a second), rest, and
  the start of the US06 drive cycle, whose current changes sign.
- ``bts_record_step_name_no_tie.xls``: records 1-20 of ``10℃/300N/0.5C/Battery No.3.xls``, Mendeley
  Data doi:10.17632/dszd9mmd5j.1, CC BY 4.0 (bdc_000070). No timestamps tie.
- ``bts_record_step_name.xls``: records 14926-14975 of the same workbook. Two pairs tie.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import bds

FIXTURES = Path(__file__).parent / "fixtures" / "neware"
CLOCK_COLUMNS = ["Source Time Tie", "Source Step Time", "Source Wall Time"]


def _read(name):
    return bds.read_with_report(FIXTURES / name, cycler="neware")


def test_a_step_with_no_timed_interval_is_counter_only():
    df, report = _read("record_capacity_cutoff_tie.xlsx")
    assert df["record_index"].to_list() == list(range(7940, 7951))
    check = report.metadata["step_capacity_check"]
    discharge, rest = check["steps"]
    assert (discharge["first_record"], discharge["last_record"]) == ("7940", "7941")
    assert discharge["timed_intervals"] == 0
    assert discharge["status"] == "counter_only"  # was counter_assisted: nothing was checked independently
    (comparison,) = discharge["comparisons"]
    assert comparison["status"] == "counter_only" and comparison["difference_ah"] is None
    assert comparison["counter_supplement_ah"] == pytest.approx(0.36504024 - 0.36498956)
    assert rest["status"] == "checked"
    assert check["status"] == "partial"
    assert (check["checked_steps"], check["counter_only_steps"]) == (1, 1)
    assert any("not checked independently in 1 step occurrence(s)" in w for w in report.warnings)
    assert not any("uses instrument counter increments" in w for w in report.warnings)


def test_a_counter_assisted_step_does_not_hide_a_step_that_could_not_be_compared():
    _, report = _read("record_drive_cycle_after_charge.xlsx")
    check = report.metadata["step_capacity_check"]
    assert [s["status"] for s in check["steps"]] == ["counter_assisted", "checked", "not_assessable"]
    assert check["steps"][2]["unchecked"] == ["The current changes sign within this occurrence."]
    assert check["status"] == "partial"  # was counter_assisted
    assert (check["checked_steps"], check["counter_only_steps"]) == (2, 0)


def test_a_fully_timed_file_stays_checked():
    _, report = _read("bts_record_step_name.xls")
    check = report.metadata["step_capacity_check"]
    assert check["status"] == "checked" and check["counter_only_steps"] == 0


def test_the_clock_columns_do_not_depend_on_whether_anything_ties(tmp_path):
    tied, tied_report = _read("bts_record_step_name.xls")
    untied, untied_report = _read("bts_record_step_name_no_tie.xls")
    assert "neware_timestamp_ties" in tied_report.metadata
    assert "neware_timestamp_ties" not in untied_report.metadata
    for df in (tied, untied):
        assert [c for c in df.columns if c.startswith("Source ")] == CLOCK_COLUMNS
    assert untied["Source Time Tie"].to_list() == [False] * 20
    assert untied["Source Step Time"][1] == "0:00:01.000"
    assert untied["Source Wall Time"][0] == "2023-09-22 12:15:59"
    headers = []
    for name in ("bts_record_step_name.xls", "bts_record_step_name_no_tie.xls"):
        out = tmp_path / f"{name}.csv"
        bds.convert(FIXTURES / name, out, cycler="neware")
        header = out.read_text(encoding="utf-8").splitlines()[0].split(",")
        headers.append([c for c in header if c.startswith("Source ")])
    assert headers[0] == headers[1] == CLOCK_COLUMNS


def test_a_layout_with_all_three_clocks_keeps_all_three():
    df, _ = _read("record_capacity_cutoff_tie.xlsx")
    assert [c for c in df.columns if c.startswith("Source ")] == [
        "Source Time Tie",
        "Source Elapsed Time",
        "Source Step Time",
        "Source Wall Time",
    ]


def test_report_traces_generated_clocks_to_original_record_headers(tmp_path):
    path = FIXTURES / "record_capacity_cutoff_tie.xlsx"
    output = tmp_path / "converted.csv"
    report = bds.convert(
        path,
        output,
        cycler="neware",
        keep_raw=True,
        metadata={"source_columns": ["overridden"], "derived_clock_columns": {}},
    )
    headings = report.metadata["source_columns"]
    assert {"Total Time", "Time", "Date"} <= set(headings)
    clocks = report.metadata["derived_clock_columns"]
    assert set(clocks).isdisjoint(headings)
    assert set(clocks) <= set(report.metadata["raw_columns"])
    sources = {item.column: item.source for item in report.provenance}
    assert sources["Source Elapsed Time"] == "Total Time"
    assert sources["Source Step Time"] == "Time"
    assert sources["Source Wall Time"] == "Date"
    assert sources["Source Time Tie"] == report.metadata["test_time_source"]
    assert bds.explain(path, cycler="neware").source_columns == headings

    saved = json.loads(output.with_suffix(".csv.conversion-report.json").read_text(encoding="utf-8"))
    assert saved["metadata"]["derived_clock_columns"] == clocks
    ties = saved["metadata"]["neware_timestamp_ties"]["pairs"]
    assert any((tie["first_record"], tie["last_record"]) == ("7940", "7941") for tie in ties)
