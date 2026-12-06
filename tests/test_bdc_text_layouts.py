import json
from pathlib import Path

import pytest

import bds
from battery_data_steward.exceptions import InconsistentSourceError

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


def test_pack_voltage_is_distinct_from_individual_cell_measurements(tmp_path):
    path = tmp_path / "two_cells.csv"
    path.write_text(
        "Time [s],Cell 1 voltage [V],Cell 2 voltage [V],Battery voltage [V],Current [A]\n"
        "0,2.9394,2.8734,5.8124,0.0008\n"
        "0.05,2.9446,2.8700,5.8140,4.6\n",
        encoding="utf-8",
    )

    unmapped, automatic = bds.read_with_report(path, strict=False)
    assert "voltage_v" not in unmapped.columns
    assert not automatic.validation.valid

    profile = {
        "columns": {"voltage_v": "Battery voltage [V]"},
        "raw_current_sign": "discharge-positive",
    }
    frame, report = bds.read_with_report(path, profile=profile, keep_raw=True)

    assert report.validation.valid
    assert frame["voltage_v"].to_list() == [5.8124, 5.8140]
    assert frame["current_a"].to_list() == [-0.0008, -4.6]
    assert frame["raw:Cell 1 voltage [V]"].to_list() == [2.9394, 2.9446]
    assert report.metadata["raw_current_sign"] == "discharge-positive"
    assert any(p.source == "profile.raw_current_sign" and "flipped" in p.transform for p in report.provenance)
    assert next(p for p in report.provenance if p.column == "voltage_v").source == "Battery voltage [V]"

    original, _ = bds.read_with_report(path, profile=profile, current_sign="preserve")
    assert original["current_a"].to_list() == [0.0008, 4.6]


def test_chinese_absolute_clock_drives_elapsed_time_across_a_step_reset(tmp_path):
    source = tmp_path / "records.csv"
    source.write_text(
        "记录号,绝对时间,相对时间(h:min:s.ms),实际电压(V),实际电流(A)\n"
        "1,2024-12-31 23:59:59.990,00:00:00.000,3.1,0\n"
        "2,2025-01-01 00:00:00.000,00:00:00.010,3.2,0.6\n"
        "3,2025-01-01 00:00:00.010,00:00:00.000,3.3,0\n",
        encoding="utf-8",
    )

    assert bds.detect_kind(source).kind == "timeseries"
    data, report = bds.read_with_report(source, cycler="generic")

    assert report.validation.valid
    assert data["record_index"].to_list() == [1, 2, 3]
    assert data["test_time_s"].to_list() == pytest.approx([0.0, 0.01, 0.02], abs=2e-7)
    assert next(p for p in report.provenance if p.column == "date_time").source == "绝对时间"


@pytest.mark.parametrize("profile", [None, {"columns": {"date_time": "time"}}])
def test_calendar_clock_is_not_used_as_a_duration(profile):
    frame, report = bds.read_with_report(FIXTURES / "bdc_000435.csv", profile=profile)
    assert report.validation.valid
    assert frame["date_time"][0] == "2026-11-07 11:35:48"
    assert frame["test_time_s"].head(3).to_list() == [0.0, 1.0, 2.0]
    assert frame["voltage_v"][0] == pytest.approx(42.847)
    assert next(p for p in report.provenance if p.column == "test_time_s").source == "unix_time_s"


@pytest.mark.parametrize("count", [2, 3])
def test_bitrode_footer_is_validated_and_preserved_as_source_evidence(tmp_path, count):
    source = tmp_path / "test_export.csv"
    source.write_text(
        "Test Name, A123 test\n"
        "Total Time,Current,Voltage,Instantaneous Amps,Instantaneous Volts,Data Acquisition Flag,\n"
        "1,0,3.29,0,3.30,S,\n2,1,3.30,0.98,3.31,Q,\n"
        f"Total Number of Data Lines in the Database: {count:010d}\n",
        encoding="utf-8",
    )
    if count == 3:
        with pytest.raises(InconsistentSourceError, match="declares 3 data rows"):
            bds.read_with_report(source, strict=False)
        return

    data, report = bds.read_with_report(source, current_sign="preserve", keep_raw=True)

    assert report.validation.valid
    assert data["current_a"].to_list() == [0.0, 0.98]
    assert data["voltage_v"].to_list() == [3.30, 3.31]
    assert data["raw:Data Acquisition Flag"].to_list() == ["S", "Q"]
    assert data["raw:Current"].to_list() == [0, 1]
    assert data["raw:Voltage"].to_list() == [3.29, 3.30]
    assert report.metadata["source_context"]["bitrode_footer"] == {
        "source_line": 5,
        "declared_rows": 2,
        "text": "Total Number of Data Lines in the Database: 0000000002",
    }


# Header of the TU Berlin export in BDC v02.12.2026 bdc_000074 (raw_CU_diffT/TC23LFP09/TC23LFP09_05deg.parquet):
# a cycling time series whose impedance columns are present but empty in every row.
_CYCLING_WITH_EMPTY_EIS_COLUMNS = [
    "Absolute Time[yyyy-mm-dd hh:mm:ss]",
    "Testtime[s]",
    "StepID",
    "Steptime[s]",
    "Voltage[V]",
    "Current[A]",
    "Temperature[°C]",
    "Aux_U[V]",
    "Aux_I[A]",
    "Aux_T[°C]",
    "EISFreq[Hz]",
    "Zabs[Ohm]",
    "Phase[°]",
    "Zre[Ohm]",
    "Zim[Ohm]",
    "DC_Current[A]",
    "Capacity_Step[Ah]",
]


def test_empty_impedance_columns_do_not_make_a_cycling_export_eis(tmp_path):
    import polars as pl

    eis_columns = {"EISFreq[Hz]", "Zabs[Ohm]", "Phase[°]", "Zre[Ohm]", "Zim[Ohm]"}
    rows = 6
    values = {
        "Testtime[s]": [float(i) for i in range(rows)],
        "StepID": [4] * rows,
        "Steptime[s]": [float(i) for i in range(rows)],
        "Voltage[V]": [3.30 + 0.01 * i for i in range(rows)],
        "Current[A]": [1.0] * rows,
        "Capacity_Step[Ah]": [0.0003 * i for i in range(rows)],
    }
    frame = pl.DataFrame(
        {
            name: pl.Series(name, values.get(name, [None] * rows), dtype=pl.Float64)
            for name in _CYCLING_WITH_EMPTY_EIS_COLUMNS
        }
    )
    path = tmp_path / "cycling.parquet"
    frame.write_parquet(path)

    assert bds.detect_kind(path).kind == "timeseries"
    data, report = bds.read_with_report(path, strict=False)
    assert report.validation.valid
    assert data.height == rows

    with_impedance = frame.with_columns(
        pl.when(pl.col("Testtime[s]") == 0).then(1000.0).otherwise(None).alias(name)
        for name in sorted(eis_columns)
    )
    with_impedance.write_parquet(path)
    assert bds.detect_kind(path).kind == "eis"


def test_a_header_only_impedance_table_is_still_eis(tmp_path):
    path = tmp_path / "empty_spectrum.csv"
    path.write_text("Frequency (Hz),Z' (Ohm),Z'' (Ohm)\n", encoding="utf-8")

    assert bds.detect_kind(path).kind == "eis"


def test_eis_with_bracketed_cartesian_units_uses_the_measured_components(tmp_path):
    # Headers from the TU Berlin bdc_000074 archive, doi:10.14279/depositonce-25036.
    path = tmp_path / "spectrum.csv"
    path.write_text(
        "EISFreq[Hz],Zabs[Ohm],Phase[°],Zre[Ohm],Zim[Ohm]\n"
        "1,0.141421356,2.35619449,0.10,-0.10\n"
        "10,0.05,1.57079633,0.05,0\n",
        encoding="utf-8",
    )
    assert bds.detect_kind(path).kind == "eis"
    frame = bds.read_eis(path)
    assert frame["Frequency_Hz"].to_list() == [10.0, 1.0]
    assert frame["Zre_exp_Ohm"].to_list() == [0.05, 0.10]
    assert frame["Zim_exp_Ohm"].to_list() == [0.0, -0.10]
    assert frame["Phase_exp_deg"].to_list() == [0.0, -45.0]
    assert frame["Phase[°]"].to_list() == [1.57079633, 2.35619449]

    report = bds.convert_eis(path, tmp_path / "out.csv")
    evidence = next(issue.details for issue in report.issues if issue.code == "eis-source")
    assert evidence["columns"] == {"frequency": "EISFreq[Hz]", "real": "Zre[Ohm]", "imaginary": "Zim[Ohm]"}
    assert evidence["frequency_unit_source"] == evidence["impedance_unit_source"] == "header"
    assert evidence["outputs"]["Phase_exp_deg"]["kind"] == "computed"


def test_rows_with_values_only_under_header_less_columns_are_set_aside(tmp_path):
    # Pattern of the Digatron export in BDC v02.12.2026 bdc_000198: the header names 14 columns and the rows
    # carry empty trailing fields; at a few step ends a row holds a single value in a header-less field and
    # nothing under any named column.
    header = "Step,Status,Step Time,Prog Time,Voltage,Current,,,"
    rows = [
        "1,PAU,0,0,3.60,0.0,,,",
        "1,PAU,1,1,3.60,0.0,,,",
        ",,,,,,,,-0.027117951",
        "2,DCH,0,2,3.55,-1.0,,,",
        ",,,,,,,,",
        "2,DCH,1,3,3.50,-1.0,,,0.5",
    ]
    path = tmp_path / "digatron.csv"
    path.write_text(header + "\n" + "\n".join(rows) + "\n", encoding="utf-8")

    data, report = bds.read_with_report(path, strict=False)

    assert report.validation.valid
    assert data["voltage_v"].to_list() == [3.60, 3.60, 3.55, 3.50]
    set_aside = report.metadata["header_less_rows"]
    assert set_aside["count"] == 1
    assert set_aside["rows"][0]["data_row"] == 2
    assert [float(value) for value in set_aside["rows"][0]["values"].values()] == [-0.027117951]
    assert any("columns without a header" in warning for warning in report.warnings)

    path.write_text(header + "\n" + "\n".join([*rows, *[rows[2]] * 50]) + "\n", encoding="utf-8")
    output = tmp_path / "out.csv"
    bds.convert(path, output)
    sidecar = json.loads(output.with_suffix(".csv.conversion-report.json").read_text(encoding="utf-8"))
    assert len(sidecar["metadata"]["header_less_rows"]["rows"]) == 51


def test_named_unnamed_column_is_not_removed(tmp_path):
    source = tmp_path / "named.csv"
    source.write_text(
        "Step,Status,Step Time,Prog Time,Voltage,Current,Unnamed: 6\n"
        "1,PAU,0,0,3.60,0,0\n1,PAU,1,1,3.60,0,1\n,,,,,,2\n",
        encoding="utf-8",
    )

    data, report = bds.read_with_report(source, strict=False)

    assert data.height == 3
    assert "header_less_rows" not in report.metadata
