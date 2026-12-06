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

    profile = {"raw_current_sign": "discharge-positive"}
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


# Columns of the KIT battery-ageing pulse files in BDC v02.12.2026 bdc_000184 (cell_plsv2_*.csv). The authors'
# example scripts (energystatusdata/bat-age-data-scripts) define v_raw_V/i_raw_A as cell voltage and current
# and use absolute timestamps for every record family except log_age, whose timestamp_s counts seconds from
# the start of the experiment.
_KIT_PULSE_HEADER = "timestamp_s;timestamp_origin;seq_nr;v_raw_V;i_raw_A"


def _kit_pulse(path, first_timestamp):
    rows = [
        (first_timestamp + offset, n, 3.34 + 0.01 * n, 0.8 if n else 0.0)
        for n, offset in enumerate((0.0, 0.001, 0.003, 0.010, 0.2))
    ]
    path.write_text(
        _KIT_PULSE_HEADER + "\n" + "".join(f"{t:.3f};1;{n};{v:.4f};{i:.4f}\n" for t, n, v, i in rows),
        encoding="utf-8",
    )


def test_seconds_timestamp_with_calendar_values_is_the_utc_clock(tmp_path):
    path = tmp_path / "cell_plsv2_P001_1_S01_C10.csv"
    _kit_pulse(path, 1_665_659_591.0)

    data, report = bds.read_with_report(path, strict=False)

    assert report.validation.valid
    assert data["unix_time_s"][0] == pytest.approx(1_665_659_591.0)
    # Unix seconds near 1.7e9 carry about 2e-7 s of float64 resolution, far below the 1 ms of the source.
    assert data["test_time_s"].to_list() == pytest.approx([0.0, 0.001, 0.003, 0.010, 0.2], abs=1e-6)
    source = {p.column: (p.source, p.transform) for p in report.provenance}
    assert source["unix_time_s"][0] == "timestamp_s"
    assert source["test_time_s"] == ("unix_time_s", "derived elapsed seconds from timestamp")


def test_seconds_timestamp_counting_from_an_experiment_start_is_not_read_as_a_date(tmp_path):
    path = tmp_path / "cell_log_age.csv"
    _kit_pulse(path, 2_592_000.0)  # 30 days after the start, as in the authors' log_age example

    data, report = bds.read_with_report(path, strict=False)

    assert "unix_time_s" not in data.columns
    assert any(issue.code == "missing-required-column" for issue in report.validation.issues)


def test_a_recorded_test_time_takes_precedence_over_a_seconds_timestamp(tmp_path):
    path = tmp_path / "both.csv"
    path.write_text(
        "Test Time (s),timestamp_s,Voltage (V),Current (A)\n0,1665659591,3.4,0\n1,1665659592,3.5,1\n",
        encoding="utf-8",
    )

    _data, report = bds.read_with_report(path, strict=False)

    source = {p.column: p.source for p in report.provenance}
    assert source["test_time_s"] == "Test Time (s)"
    assert source.get("unix_time_s") != "timestamp_s"
