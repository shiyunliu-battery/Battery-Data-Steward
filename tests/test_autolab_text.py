"""NOVA text exports of a Metrohm Autolab, and the impedance headers that differ only in their primes."""

import math
from pathlib import Path

import pytest

import bds

FIXTURES = Path(__file__).parent / "fixtures" / "autolab"
CHARGE = FIXTURES / "charge-two-measurements-excerpt.txt"
SWEEP = FIXTURES / "fra-excerpt.txt"


def _rows(path: Path) -> list[list[float]]:
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    return [[float(value) for value in line.split("\t")] for line in lines if line[0].isdigit()]


def test_text_export_with_two_measurements():
    rows = _rows(CHARGE)

    data, report = bds.read_with_report(CHARGE)

    assert (report.cycler, bds.detect_kind(CHARGE).kind) == ("autolab", "timeseries")
    assert data["current_a"].to_list() == [row[1] for row in rows]
    assert data["voltage_v"].to_list() == [row[2] for row in rows]
    assert data["source_capacity_ah"].to_list() == pytest.approx([row[3] / 3600 for row in rows], rel=1e-12)
    assert [row[3] for row in rows].count(0) == 2  # the counter starts again with the second measurement
    assert report.unmapped_columns == []
    assert not [warning for warning in report.warnings if "sign" in warning]


def test_text_export_of_a_sweep_keeps_the_parts_apart_from_the_modulus():
    rows = _rows(SWEEP)

    assert (bds.detect(SWEEP).cycler, bds.detect_kind(SWEEP).kind) == ("autolab", "eis")
    data = bds.read_eis(SWEEP)

    assert data["Frequency_Hz"].to_list() == [row[0] for row in rows]
    assert data["Zre_exp_Ohm"].to_list() == [row[1] for row in rows]
    assert data["-Zim_exp_Ohm"].to_list() == [row[2] for row in rows]
    assert data["Phase_exp_deg"].to_list() == pytest.approx([-row[4] for row in rows], rel=1e-9)


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        (("|Z|", "Phase (deg)"), (5 * math.cos(math.pi / 6), 2.5)),
        (("Z (\u03a9)", "Phase (\u00b0)"), (5 * math.cos(math.pi / 6), 2.5)),
        (("Z (\u03a9)", "-Phase (\u00b0)"), (5 * math.cos(math.pi / 6), -2.5)),
        (("Z' (\u03a9)", "-Z'' (\u03a9)"), (5, -30)),
        (("Z' (\u03a9)", '"-Z"" (\u03a9)"'), (5, -30)),
        (("Z\u2032", "\u2212Z\u2033"), (5, -30)),
    ],
)
def test_primes_and_modulus_are_not_confused(tmp_path, headers, expected):
    path = tmp_path / "sweep.csv"
    path.write_text(f"Frequency (Hz),{','.join(headers)}\n10,5,30\n5,5,30\n", encoding="utf-8")

    data = bds.read_eis(path)

    assert data.select("Zre_exp_Ohm", "Zim_exp_Ohm").row(0) == pytest.approx(expected)
