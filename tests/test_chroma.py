from pathlib import Path

import polars as pl
import pytest

import bds

EXCERPT = Path(__file__).parent / "fixtures" / "chroma" / "battery-pro-excerpt.csv"


def test_battery_pro_report_is_detected_with_its_recipe():
    assert bds.detect(EXCERPT).cycler == "chroma"

    _data, report = bds.read_with_report(EXCERPT)

    assert report.validation.valid
    information = {item["key"]: item["value"] for item in report.metadata["source_context"]["information"]}
    assert information["Recipe Name"] == "STATO_INIZIALE_cell53"
    source = {item.column: item.source for item in report.provenance}
    assert source["test_time_s"] == "Test Time(ms)"
    assert source["date_time"] == "Test Time"


def test_current_magnitude_is_signed_by_step_mode_including_step_end_records():
    data, report = bds.read_with_report(EXCERPT)

    discharge = data.filter(pl.col("step_index") == 2)
    assert discharge["current_a"].max() < 0
    assert discharge["current_a"][-1] == pytest.approx(-0.399)  # Status StepFinishByCut_V_Low
    assert data.filter(pl.col("step_index") == 4)["current_a"].min() > 0
    assert report.metadata["chroma"] == {"direction_contrary_rows": 0, "direction_unknown_rows": 0}


def test_step_counters_split_by_direction_with_kilowatt_hours_in_watt_hours():
    data, report = bds.read_with_report(EXCERPT)

    assert report.metadata["accumulator_reset_scope"] == "step"
    discharge = data.filter(pl.col("step_index") == 2)
    assert discharge["discharge_capacity_ah"][-1] == pytest.approx(0.499)
    assert discharge["discharge_energy_wh"][-1] == pytest.approx(1.7)
    assert set(discharge["charge_capacity_ah"].drop_nulls()) <= {0.0}


def test_the_signed_current_is_described_once():
    # Battery Context compares one description per source column between files (bdc_000441).
    _data, report = bds.read_with_report(EXCERPT)

    (current,) = [item for item in report.provenance if item.column == "current_a"]
    assert current.source == "Current(A)"
    assert current.transform == "magnitude signed by the direction in Step Mode or Power(W)"


def test_each_step_keeps_its_label_its_loop_and_why_it_ended():
    data, report = bds.read_with_report(EXCERPT)

    last = data.group_by("step_index", maintain_order=True).last()
    assert last["step_label"].to_list()[:4] == ["REST", "CC Discharge", "REST", "CC-CV Charge"]
    assert last["step_end"].to_list()[:4] == ["time", "voltage", "time", "current"]
    assert last["step_end"][4] is None  # the excerpt stops inside this step
    assert data["step_end"].drop_nulls().len() == 4
    assert set(data["loop_index"]) == {1}
    assert {item.column: item.source for item in report.provenance}["step_end"] == "Status"


def test_the_step_facts_survive_an_export(tmp_path):
    data = bds.read(EXCERPT)
    for target in ("bds", "bdf"):
        out = tmp_path / f"{target}.parquet"
        bds.convert(EXCERPT, out, format="parquet", target=target)
        again = bds.read(out)
        for column in ("loop_index", "step_label", "step_end"):
            assert again[column].to_list() == data[column].to_list()


# Layouts shortened from the Chroma 17020 reports in bdc_000426; the values are made up, because the licence of that
# dataset (CC BY-NC-SA 3.0) does not allow an excerpt here. The source files open with a byte-order mark too.
_REPORT_HEADER = (
    "\ufeffChannel: 4{pad}\nSerial number: CELL_A{pad}\nRecipe name: HPPC{pad}\nUUT Model: 18650{pad}\n"
    "Test Start Time: 2023/07/10 09:00:00{pad}\nTest Stop Time: 2023/07/10 09:00:30{pad}\n\n"
)
DETAIL_REPORT = _REPORT_HEADER.format(pad="," * 13) + (
    "Step No.,Loop,Cycle,Step,TEST TIME,DWell Time(ms),Step DWell Time(ms),Step Mode,Voltage(V),Current(A),"
    "Capacity(Ah),Status,Tamb4,Tcell4\n"
    "1,1,1,1,2023/07/10 09:00:00,240,240,REST,3.7000,0,0,Rest,23.4000,24.1000\n"
    "1,1,1,1,2023/07/10 09:00:10,10000,10000,REST,3.7001,0,0,StepFinishByCut_Time,23.4000,24.1000\n"
    "2,1,1,2,2023/07/10 09:00:15,15000,5000,CC-CV Discharge,3.6000,-3.6000,-0.0050,CC_Discharge,23.4000,24.1000\n"
    "2,1,1,2,2023/07/10 09:00:20,20000,10000,CC-CV Discharge,3.5900,-3.6000,-0.0100,StepFinishByCut_Time,"
    "23.4000,24.1000\n"
    "3,1,1,3,2023/07/10 09:00:25,25000,5000,CC-CV Charge,3.8000,3.6000,0.0050,CC_Charge,23.4000,24.1000\n"
    "3,1,1,3,2023/07/10 09:00:30,30000,10000,CC-CV Charge,3.8100,3.6000,0.0100,StepFinishByCut_Time,23.4000,24.1000\n"
)
STEP_REPORT = _REPORT_HEADER.format(pad="," * 15) + (
    "Description,Step No.,Loop,Cycle,Step,STEP START TIME,STEP END TIME,Step DWell Time(ms),Step Mode,"
    "Start Voltage(V),Cut Off Voltage(V),Cut Off Current(A),Cut Off Capacity(Ah),Status,Tamb4,Tcell4\n"
    "Pulse,2,1,1,2,2023/07/10 09:00:10,2023/07/10 09:00:20,10000,CC-CV Discharge,3.7001,3.5900,-3.6000,-0.0100,"
    "StepFinishByCut_Time,23.4000,24.1000\n"
    "Pulse,3,1,1,3,2023/07/10 09:00:20,2023/07/10 09:00:30,10000,CC-CV Charge,3.5900,3.8100,3.6000,0.0100,"
    "StepFinishByCut_Time,23.4000,24.1000\n"
)


def test_detail_report_keeps_the_signed_current_and_both_clocks(tmp_path):
    path = tmp_path / "Detail_CELL_A.csv"
    path.write_text(DETAIL_REPORT, encoding="utf-8")

    detection = bds.detect(path)
    data, report = bds.read_with_report(path)

    assert (detection.cycler, detection.confidence) == ("chroma", 0.95)
    assert bds.detect_kind(path).kind == "timeseries"
    assert report.validation.valid
    assert data["test_time_s"].to_list() == [0.24, 10, 15, 20, 25, 30]
    assert data["step_time_s"].to_list() == [0.24, 10, 5, 10, 5, 10]
    assert data["date_time"][2] == "2023/07/10 09:00:15"
    assert data["current_a"].to_list() == [0, 0, -3.6, -3.6, 3.6, 3.6]
    assert data["step_index"].to_list() == [1, 1, 2, 2, 3, 3]
    assert data["step_end"].to_list() == [None, "time", None, "time", None, "time"]
    assert report.metadata["chroma"] == {"direction_contrary_rows": 0, "direction_unknown_rows": 0}
    information = {item["key"]: item["value"] for item in report.metadata["source_context"]["information"]}
    assert information["Recipe name"] == "HPPC"
    # the channels after Status have names the operator chose; their role is not guessed
    assert {"Tamb4", "Tcell4"} <= set(report.metadata["unmapped_columns"])


def test_detail_report_splits_its_signed_capacity(tmp_path):
    path = tmp_path / "Detail_CELL_A.csv"
    path.write_text(DETAIL_REPORT, encoding="utf-8")

    data, report = bds.read_with_report(path)

    assert data["charge_capacity_ah"].to_list() == [0, 0, None, None, 0.005, 0.01]
    assert data["discharge_capacity_ah"].to_list() == [0, 0, 0.005, 0.01, None, None]
    assert report.metadata["accumulator_reset_scope"] == "step"


def test_detail_report_counts_records_whose_sign_contradicts_the_step_mode(tmp_path):
    path = tmp_path / "Detail_CELL_A.csv"
    path.write_text(
        DETAIL_REPORT.replace("3.6000,-3.6000,-0.0050", "3.6000,3.6000,-0.0050"), encoding="utf-8"
    )

    _data, report = bds.read_with_report(path, strict=False)

    assert report.metadata["chroma"]["direction_contrary_rows"] == 1
    assert any("opposite to the sign of Current(A)" in warning for warning in report.warnings)


def test_step_report_is_a_summary_and_not_a_time_series(tmp_path):
    path = tmp_path / "Step_CELL_A.csv"
    path.write_text(STEP_REPORT, encoding="utf-8")

    assert bds.detect(path).cycler == "chroma"
    assert bds.detect_kind(path).kind == "summary"
    with pytest.raises(bds.ConversionError, match="one row per step; read the Detail report"):
        bds.read(path)
    with pytest.raises(bds.ConversionError, match="Step report"):
        bds.read(path, cycler="generic", strict=False)
