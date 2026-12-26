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
