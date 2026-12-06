from pathlib import Path

import polars as pl
import pytest

import bds
from battery_data_steward.exceptions import ConversionError, InconsistentSourceError

FIXTURES = Path(__file__).parent / "fixtures" / "digatron"
RPT = FIXTURES / "publisher-rpt-excerpt.csv"
CYCLING = FIXTURES / "publisher-cycling-excerpt.csv"


def test_digatron_export_is_detected_and_read_with_its_information_block():
    assert bds.detect(RPT).cycler == "digatron"

    data, report = bds.read_with_report(RPT, strict=False)

    assert report.validation.valid
    information = {item["key"]: item["value"] for item in report.metadata["source_context"]["information"]}
    assert information["Measurement ID"] == "15874"
    assert information["Program"] == "682 - SadiaRPT_0p5_0p3_120"
    assert report.metadata["source_context"]["units"]["Voltage"] == "V"
    # The programme-start record has zero placeholders for voltage and current and is set aside.
    assert report.metadata["source_context"]["programme_start_records"][0]["Status"] == "..."
    assert data["voltage_v"].min() > 3.0
    assert data["test_time_s"][0] == pytest.approx(0.058)
    assert data["step_index"][0] == 5
    # The row whose only value is in an unnamed column is set aside by the table reader.
    assert report.metadata["header_less_rows"]["count"] == 1
    assert list(report.metadata["header_less_rows"]["rows"][0]["values"].values()) == [
        pytest.approx(-0.027117951)
    ]


def test_digatron_columns_map_with_units_and_named_temperature_channel():
    data, report = bds.read_with_report(RPT, strict=False)
    source = {item.column: item.source for item in report.provenance}

    assert source["test_time_s"] == "Prog Time"
    assert source["step_time_s"] == "Step Time"
    assert source["power_w"] == "Watt"
    assert source["temperature_t1_deg_c"] == "LogTemp001"
    assert any("LogTemp001 states no unit" in warning for warning in report.warnings)
    pulse = data.filter(pl.col("Digatron Status") == "DCH")
    assert pulse["current_a"].max() <= 0  # discharge is negative in the export and stays so


def test_columns_without_a_name_are_reported_and_not_interpreted():
    _data, report = bds.read_with_report(CYCLING, strict=False)

    unnamed = report.metadata["digatron"]["unnamed_columns"]
    assert [item["field"] for item in unnamed] == [13]
    assert unnamed[0]["rows_with_values"] == 11
    assert any("have no column name" in warning for warning in report.warnings)
    assert "" in report.metadata["unmapped_columns"]


def test_step_throughput_comes_from_the_running_counters_and_is_checked():
    data, report = bds.read_with_report(CYCLING, strict=False)

    discharge = data.filter((pl.col("Digatron Status") == "DCH") & pl.col("Digatron AhAccu").is_not_null())
    start = discharge["Digatron AhAccu"][0]
    assert discharge["discharge_capacity_ah"].to_list() == pytest.approx(
        [start - value for value in discharge["Digatron AhAccu"].to_list()]
    )
    assert discharge["charge_capacity_ah"].drop_nulls().to_list() == [0.0]
    charge = data.filter((pl.col("Digatron Status") == "CHA") & pl.col("Digatron AhAccu").is_not_null())
    assert charge["charge_capacity_ah"][-1] == pytest.approx(
        charge["Digatron AhAccu"][-1] - charge["Digatron AhAccu"][0]
    )
    checks = report.metadata["digatron"]["counter_checks"]
    assert checks["capacity"]["steps_over_tolerance"] == 0
    assert checks["energy"]["steps_over_tolerance"] == 0
    assert report.metadata["accumulator_reset_scope"] == "step"


def test_a_unit_other_than_the_checked_one_stops_the_read(tmp_path):
    text = RPT.read_text(encoding="utf-8").replace("[V],[A]", "[mV],[A]", 1)
    path = tmp_path / "millivolts.csv"
    path.write_text(text, encoding="utf-8")

    with pytest.raises((InconsistentSourceError, ConversionError), match=r"checked with \[V\] only"):
        bds.read_with_report(path, strict=False)


def test_watts_and_records_with_missing_status_are_read(tmp_path):
    lines = RPT.read_text(encoding="utf-8").replace("[Watt]", "[W]", 1).splitlines()
    lines.insert(23, "5,,49.999,50.050,0,0,SadiaRPT_0p5_0p3_120,0,0,0,0,0,0,24.6,,,,,")
    source = tmp_path / "watts.csv"
    source.write_text("\n".join(lines) + "\n", encoding="utf-8")

    data, report = bds.read_with_report(source, strict=False)

    assert report.metadata["source_context"]["units"]["Watt"] == "W"
    assert data.filter(pl.col("test_time_s") == 50.05)["voltage_v"].to_list() == [0.0]


def test_exported_current_signs_are_kept_and_checked_against_status(tmp_path):
    # A discharge record with a small positive reading (as in a constant-voltage hold) keeps its measured sign.
    text = CYCLING.read_text(encoding="utf-8")
    original = "7,DCH,0.311,34246.553,3,1,Sadia_0p7C_1C_140,3.97875,-4.99579,"
    assert original in text
    path = tmp_path / "noise.csv"
    path.write_text(text.replace(original, original.replace("-4.99579", "0.00036")), encoding="utf-8")

    data, report = bds.read_with_report(path, strict=False)

    assert 0.00036 in data["current_a"].to_list()
    assert report.metadata["current_sign_normalization"]["status"] == "preserved"
    assert (
        report.metadata["digatron"]["current_sign_check"]["contrary_rows"] == 0
    )  # below the 1 mA noise floor
    flipped, flipped_report = bds.read_with_report(CYCLING, strict=False, current_sign="discharge-positive")
    kept, kept_report = bds.read_with_report(CYCLING, strict=False)
    assert flipped["current_a"].to_list() == [-value for value in kept["current_a"].to_list()]
    assert (
        flipped_report.metadata["digatron"]["counter_checks"]
        == kept_report.metadata["digatron"]["counter_checks"]
    )


def test_cycle_scope_does_not_label_derived_step_counters_as_cycle_counters():
    data, report = bds.read_with_report(CYCLING, profile={"accumulator_reset_scope": "cycle"})

    assert "discharge_capacity_ah" not in data.columns
    assert "Digatron AhAccu" in data.columns
    assert report.metadata["accumulator_reset_scope"] == "cycle"
