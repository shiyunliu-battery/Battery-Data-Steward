from pathlib import Path

import pytest

import bds

EXCERPT = Path(__file__).parent / "fixtures" / "bitrode" / "visualcn-excerpt.csv"


def test_visualcn_export_is_detected_ahead_of_pec_and_keeps_its_information_lines():
    detection = bds.detect(EXCERPT)
    assert detection.cycler == "bitrode"
    assert detection.confidence > {c["cycler"]: c["confidence"] for c in detection.candidates}["pec"]

    _data, report = bds.read_with_report(EXCERPT, strict=False)

    assert report.validation.valid
    information = {item["key"]: item["value"] for item in report.metadata["source_context"]["information"]}
    assert information["Module Description"] == "FTV2-250/20-60"
    constant = report.metadata["source_context"]["constant_auxiliary_channels"]
    assert constant["Temperature A2"] == 200
    assert "Cell Voltage A1" not in constant


def test_instantaneous_values_are_mapped_and_signed_by_mode():
    data, report = bds.read_with_report(EXCERPT, strict=False)
    source = {item.column: item.source for item in report.provenance}

    assert source["voltage_v"] == "Instantaneous Volts"
    assert source["current_a"] == "Instantaneous Amps"
    charge = data.filter(data["step_index"] == 2)
    discharge = data.filter(data["step_index"] == 4)
    assert charge["current_a"].min() > 0
    assert discharge["current_a"].max() < 0
    assert not any("opposite sign to their Mode" in warning for warning in report.warnings)


def test_cumulative_discharge_counters_become_magnitudes():
    data, report = bds.read_with_report(EXCERPT, strict=False)

    assert report.metadata["accumulator_reset_scope"] == "test"
    assert data["charge_capacity_ah"].max() == pytest.approx(2.19)
    assert data["discharge_capacity_ah"].min() >= 0
    assert data["discharge_capacity_ah"].max() == pytest.approx(0.04)
    assert any(
        item.column == "discharge_capacity_ah" and "records as negative" in (item.transform or "")
        for item in report.provenance
    )
