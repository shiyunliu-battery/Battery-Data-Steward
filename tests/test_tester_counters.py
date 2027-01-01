"""Charge counters of testers that record them signed: BaSyTec result files and Scienlab reports."""

from pathlib import Path

import polars as pl
import pytest

import bds

FIXTURES = Path(__file__).parent / "fixtures"
RESULT_FILE = FIXTURES / "basytec" / "resultfile-excerpt.txt"
REPORT = FIXTURES / "scienlab" / "publisher-report-excerpt.csv"


def _records(path: Path, column_row: int, separator: str) -> pl.DataFrame:
    lines = path.read_text(encoding="cp1252").splitlines()[column_row:]
    rows = [line.split(separator) for line in lines]
    return pl.DataFrame(rows[1:], schema=rows[0], orient="row")


def test_basytec_net_counter_is_not_a_charge_capacity():
    raw = _records(RESULT_FILE, 12, "\t")
    net = raw["Ah[Ah]"].cast(pl.Float64)
    step = raw["Ah-Step"].cast(pl.Float64)

    data, report = bds.read_with_report(RESULT_FILE)

    assert report.cycler == "basytec"
    assert data["source_capacity_ah"].to_list() == net.to_list()
    assert net.min() < 0 < net.max()
    charge, discharge = raw["Command"] == "Charge", raw["Command"] == "Discharge"
    assert data.filter(charge)["charge_capacity_ah"].to_list() == step.filter(charge).to_list()
    assert data.filter(discharge)["discharge_capacity_ah"].to_list() == step.filter(discharge).abs().to_list()
    assert data.filter(charge)["discharge_capacity_ah"].null_count() == charge.sum()
    assert data.filter(discharge)["charge_capacity_ah"].null_count() == discharge.sum()
    assert data["source_energy_wh"].to_list() == raw["Wh[Wh]"].cast(pl.Float64).to_list()
    assert report.metadata["accumulator_reset_scope"] == "step"
    assert not {"Ah[Ah]", "Ah-Step", "Wh[Wh]"} & set(report.unmapped_columns)


def test_basytec_running_totals_take_precedence_over_the_step_counter(tmp_path):
    path = tmp_path / "export.txt"
    path.write_text(
        "~Resultfile from Basytec Battery Test System\n"
        "~Time[h]\tLine\tCommand\tU[V]\tI[A]\tAh[Ah]\tAh-Charge\tAh-Discharge\tAh-Step\tCyc-Count\n"
        "0\t1\tCharge\t3.5\t1\t0\t0\t0\t0\t1\n"
        "1\t1\tCharge\t3.6\t1\t1\t1\t0\t1\t1\n"
        "2\t2\tDischarge\t3.4\t-0.5\t0.5\t1\t0.5\t-0.5\t1\n"
    )

    data = bds.read(path)

    assert data["charge_capacity_ah"].to_list() == [0, 1, 1]
    assert data["discharge_capacity_ah"].to_list() == [0, 0, 0.5]
    assert data["source_capacity_ah"].to_list() == [0, 1, 0.5]


def test_basytec_step_counter_is_not_split_when_a_profile_reverses_the_current():
    data, _ = bds.read_with_report(RESULT_FILE, profile={"raw_current_sign": "discharge-positive"})

    assert "charge_capacity_ah" not in data.columns
    assert "source_capacity_ah" in data.columns


def test_scienlab_charge_counters_are_read_in_ampere_hours():
    raw = _records(REPORT, 0, ";").filter(pl.col("U[V]") != "")

    data, report = bds.read_with_report(REPORT)

    positive, negative = (raw[name].cast(pl.Float64) / 3600 for name in ("Qpos[As]", "Qneg[As]"))
    assert data["charge_capacity_ah"].to_list() == pytest.approx(positive.to_list(), rel=1e-12)
    assert data["discharge_capacity_ah"].to_list() == pytest.approx(negative.abs().to_list(), rel=1e-12)
    assert negative.max() < 0
    assert {"Epos[J]", "Eneg[J]"} <= set(report.unmapped_columns)
    (source,) = [p.source for p in report.provenance if p.column == "charge_capacity_ah"]
    assert source == "Qpos[As]"


def test_impedance_turned_into_clock_times_by_a_spreadsheet_is_refused(tmp_path):
    from datetime import timedelta

    from openpyxl import Workbook

    # one workbook of bdc_000402: 0.1 Hz became 00:01 and the resistances became durations
    path = tmp_path / "spectrum.xlsx"
    book = Workbook()
    book.active.append(["Frequency(Hz)", "R(ohm)", "X(ohm)"])
    for hours in (1, 2, 3):
        book.active.append([hours, timedelta(hours=30 + hours), timedelta(hours=50 + hours)])
    book.save(path)

    with pytest.raises(bds.ConversionError, match="holds dates or times, not numbers"):
        bds.read_eis(path)
