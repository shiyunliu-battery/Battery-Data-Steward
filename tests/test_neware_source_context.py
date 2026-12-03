"""The information sheets of a NEWARE record-layout export, kept as written in the report (issue #36)."""

from __future__ import annotations

import hashlib
import json

import pytest

import bds
from battery_data_steward.adapters.neware_context import parse_information_sheet, workbook_labels

openpyxl = pytest.importorskip("openpyxl")

RECORD_HEADER = [
    "DataPoint",
    "Step Type",
    "Time",
    "Total Time",
    "Current(A)",
    "Voltage(V)",
    "Capacity(Ah)",
    "Energy(Wh)",
    "Date",
    "Power(W)",
]


def _records(sheet, first_point, count, start_s, *, hour=9):
    sheet.append(RECORD_HEADER)
    for i in range(count):
        t = start_s + i
        sheet.append(
            [
                first_point + i,
                "CC DChg",
                f"00:00:{t:02d}",
                f"00:00:{t:02d}",
                -1.0,
                3.7 - 0.001 * t,
                round(t / 3600, 6),
                0.0,
                f"2025-08-06 {hour:02d}:00:{t:02d}",
                -3.7,
            ]
        )


def _main_workbook(
    path, *, unit_start="2025-08-06 10:00:00", log_time="2025-08-06 09:00:00", device=(55, 1, 5)
):
    """A main workbook laid out as NEWARE writes it: merged-cell grids in unit and test, a step plan, summaries,
    an event log; its records' Date runs one hour behind the unit and test start times."""
    wb = openpyxl.Workbook()
    unit = wb.active
    unit.title = "unit"
    unit.append(["127.0.0.1_55_1_5_11.xlsx"])
    unit.append(["device", *device])
    unit.append(["Start time", None, unit_start, None, "End time", None, "2025-08-06 10:00:19"])
    unit.append(["List of unit plans"])
    unit.append(["Time", "Current", "Voltage", "Capacity", "Energy", "Power", "Temperature"])
    unit.append(["hh:mm:ss", "A", "V", "Ah", "Wh", "W", "℃"])
    test = wb.create_sheet("test")
    test.append(["Test information"])
    test.append(["Start step ID", None, "1", "Volt. upper", None, "-", "P/N", None, "x"])
    test.append(["Cycle count", None, "1", "Volt. lower", None, "-", "Builder", None, "-"])
    test.append(["Current range", None, "+12/-12A", "Start time", None, unit_start, "Barcode", None, None])
    test.append(["Active material", None, "-", "Nominal capacity", None, "-", None, None, None])
    test.append([])
    test.append(["Step plan"])
    test.append(
        [
            "Step Index",
            "Step Name",
            "Step Time(hh:mm:ss.ms)",
            "Voltage(V)",
            "Current(A)",
            "Cut-off curr.(A)",
            "Capacity(Ah)",
        ]
    )
    test.append(["1", "CC DChg", None, None, "1", None, "0.005"])
    test.append(["2", "End", None, None, None, None, None])
    cycle = wb.create_sheet("cycle")
    cycle.append(["Cycle Index", "Chg. Cap.(Ah)", "DChg. Cap.(Ah)", "Chg.-DChg. Eff(%)"])
    cycle.append([1, 0.0, 0.0053, 0.0])
    step = wb.create_sheet("step")
    step.append(
        [
            "Cycle Index",
            "Step Index",
            "Step Number",
            "Step Type",
            "Step Time",
            "Oneset Date",
            "End Date",
            "Capacity(Ah)",
        ]
    )
    step.append([1, 1, 1, "CC DChg", "00:00:19", "2025-08-06 10:00:00", "2025-08-06 10:00:19", 0.0053])
    _records(wb.create_sheet("record"), 1, 10, 0)
    log = wb.create_sheet("log")
    log.append(["No.", "DataPoint", "Time", "Class", "Event", "Detailed log"])
    log.append([1, 1, log_time, "Prompt", "Start test", None])
    log.append(
        [
            2,
            20,
            "2025-08-06 09:00:19",
            "Record",
            "Main channel capacity cut-off condition",
            "Set value :0.005, Actual value :0.0053",
        ]
    )
    wb.create_sheet("idle").append(["No.", "DataPoint", "Date", "State", "Voltage(V)", "Current(A)"])
    wb.save(path)


def _continuation(path, *, with_unit=None):
    wb = openpyxl.Workbook()
    if with_unit is not None:
        unit = wb.active
        unit.title = "unit"
        unit.append(["device", *with_unit])
        records = wb.create_sheet("record")
    else:
        records = wb.active
        records.title = "record"
    _records(records, 11, 10, 10)
    wb.save(path)


def _info(context, sheet, key):
    return [e for e in context["information"] if e["at"]["sheet"] == sheet and e["key"] == key]


def test_main_and_continuation_workbooks_give_one_source_context(tmp_path):
    main, cont = tmp_path / "T.xlsx", tmp_path / "T_1.xlsx"
    _main_workbook(main)
    _continuation(cont)
    df, report = bds.read_with_report(main, cycler="neware")
    assert df.height == 20  # both workbooks' records, as before
    context = report.metadata["source_context"]
    assert context["version"] == "bds-source-context/0.1"
    assert [(f["name"], f["role"]) for f in context["files"]] == [
        ("T.xlsx", "main"),
        ("T_1.xlsx", "continuation"),
    ]
    assert context["files"][1]["sheets"] == ["record"]
    for item, path in zip(context["files"], (main, cont), strict=True):
        assert item["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()

    # key/value cells as written, each with file, sheet and row
    assert _info(context, "unit", "device")[0]["value"] == [55, 1, 5]
    assert _info(context, "unit", "Start time")[0] == {
        "key": "Start time",
        "value": "2025-08-06 10:00:00",
        "at": {"file": "T.xlsx", "sheet": "unit", "row": 3, "column": 1},
        "value_columns": [3],
    }
    assert _info(context, "test", "Nominal capacity")[0]["value"] == "-"  # not interpreted
    assert _info(context, "test", "Current range")[0]["value"] == "+12/-12A"
    assert _info(context, "test", "Barcode")[0]["value"] is None
    units = {e["key"]: e["value"] for e in context["information"] if e.get("group") == "List of unit plans"}
    assert units["Current"] == "A" and units["Temperature"] == "℃"

    roles = {t["role"]: t for t in context["tables"]}
    assert set(roles) == {"programme", "instrument_cycles", "instrument_steps", "events", "idle"}
    plan = roles["programme"]
    assert (plan["file"], plan["sheet"], plan["title"], plan["header_row"]) == (
        "T.xlsx",
        "test",
        "Step plan",
        8,
    )
    assert plan["rows"][0] == {"row": 9, "values": ["1", "CC DChg", None, None, "1", None, "0.005"]}
    assert roles["instrument_steps"]["rows"][0]["values"][5] == "2025-08-06 10:00:00"
    assert roles["events"]["row_count"] == 2 and roles["idle"]["row_count"] == 0
    assert "Step plan" in [n["text"] for n in context["notes"]]


def test_clock_offsets_between_sheets_are_reported_not_changed(tmp_path):
    main = tmp_path / "T.xlsx"
    _main_workbook(main)
    df, report = bds.read_with_report(main, cycler="neware")
    context = report.metadata["source_context"]
    landmarks = {tuple(o["compared"]): o["seconds"] for o in context["clock_landmark_differences"]}
    assert landmarks[("first record Date", "unit Start time")] == 3600
    assert landmarks[("first record Date", "test Start time")] == 3600
    assert len(context["clock_offsets"]) == 1
    offset = context["clock_offsets"][0]
    assert offset["compared"] == ["first record Date", "first step onset"]
    assert offset["seconds"] == 3600 and offset["basis"] == "matched_step_start"
    assert offset["at"][0] == {
        "file": "T.xlsx",
        "sheet": "record",
        "row": 2,
        "column": RECORD_HEADER.index("Date") + 1,
        "record": "1",
    }
    assert any("first step onset is +3600 s from the first record Date" in w for w in report.warnings)
    assert str(df["date_time"][0]).startswith("2025-08-06 09:00:00")  # the record clock is kept


def test_agreeing_clocks_raise_no_warning(tmp_path):
    main = tmp_path / "T.xlsx"
    _main_workbook(main, unit_start="2025-08-06 09:00:00")
    wb = openpyxl.load_workbook(main)
    wb["step"]["F2"] = "2025-08-06 09:00:00"
    wb["step"]["G2"] = "2025-08-06 09:00:19"
    wb["unit"]["G3"] = "2025-08-06 09:00:09"
    wb.save(main)
    _, report = bds.read_with_report(main, cycler="neware")
    assert not any("clocks differ" in w for w in report.warnings)


def test_continuation_information_is_kept_once_or_flagged_when_it_differs(tmp_path):
    main, cont = tmp_path / "T.xlsx", tmp_path / "T_1.xlsx"
    _main_workbook(main)
    _continuation(cont, with_unit=(55, 1, 5))
    _, report = bds.read_with_report(main, cycler="neware")
    device = _info(report.metadata["source_context"], "unit", "device")
    assert len(device) == 1 and device[0]["also_in"][0]["file"] == "T_1.xlsx"

    _continuation(cont, with_unit=(55, 1, 6))
    _, report = bds.read_with_report(main, cycler="neware")
    device = _info(report.metadata["source_context"], "unit", "device")
    assert [d["value"] for d in device] == [[55, 1, 5], [55, 1, 6]]
    assert any("unit 'device' differs between T.xlsx" in w for w in report.warnings)


def test_convert_writes_the_source_context_beside_the_export(tmp_path):
    main = tmp_path / "T.xlsx"
    _main_workbook(main)
    out = tmp_path / "T.csv"
    bds.convert(main, out, cycler="neware", metadata={"source_context": "user value", "operator": "me"})
    sidecar = json.loads((tmp_path / "T.csv.conversion-report.json").read_text(encoding="utf-8"))
    context = sidecar["metadata"]["source_context"]
    assert (
        isinstance(context, dict) and context["files"][0]["name"] == "T.xlsx"
    )  # user metadata cannot replace it
    assert sidecar["metadata"]["operator"] == "me"


def test_parse_merged_cell_grid_pairs_keys_with_their_values():
    rows = [
        ("Test information",),
        ("Start step ID", None, "1", "Volt. upper", None, "-", "P/N", None, "x"),
        ("Cycle count", None, "10", "Volt. lower", None, "-", "Builder", None, "-"),
        ("Current range", None, "+12/-12A", "Start time", None, "2026-07-09 10:38:01", "Barcode", None, None),
        ("device", 55, 1, 5),
    ]
    parsed = parse_information_sheet("f.xlsx", "test", rows)
    pairs = {e["key"]: e["value"] for e in parsed["entries"]}
    assert (
        pairs["Volt. upper"] == "-" and pairs["P/N"] == "x" and pairs["Start time"] == "2026-07-09 10:38:01"
    )
    assert pairs["Barcode"] is None
    assert pairs["device"] == [55, 1, 5]
    assert [n["text"] for n in parsed["notes"]] == ["Test information"]


def test_parse_table_sheet_keeps_every_row_with_its_row_number():
    rows = [
        ("No.", "DataPoint", "Time", "Event"),
        (1, 1, "2026-07-09 09:38:01", "Start test"),
        (),
        (2, 9, "2026-07-09 09:38:09", "Finished test"),
    ]
    parsed = parse_information_sheet("f.xlsx", "log", rows)
    (table,) = parsed["tables"]
    assert table["columns"] == ["No.", "DataPoint", "Time", "Event"]
    assert [r["row"] for r in table["rows"]] == [2, 4]
    assert table["row_count"] == 2 and not table["truncated"]


def test_the_source_context_names_workbooks_without_machine_paths(tmp_path):
    main, cont = tmp_path / "T.xlsx", tmp_path / "T_1.xlsx"
    _main_workbook(main)
    _continuation(cont)
    _, report = bds.read_with_report(main, cycler="neware")
    context = report.metadata["source_context"]
    assert [f["name"] for f in context["files"]] == ["T.xlsx", "T_1.xlsx"]
    assert all("path" not in f for f in context["files"])
    assert str(tmp_path) not in json.dumps(context, ensure_ascii=False)


def test_workbooks_that_share_a_name_are_named_by_their_relative_path(tmp_path):
    first, second = tmp_path / "a" / "Battery No.1.xls", tmp_path / "b" / "Battery No.1.xls"
    for path in (first, second):
        path.parent.mkdir()
        path.write_bytes(b"")
    assert workbook_labels([first, second]) == {first: "a/Battery No.1.xls", second: "b/Battery No.1.xls"}
    assert workbook_labels([first]) == {first: "Battery No.1.xls"}
