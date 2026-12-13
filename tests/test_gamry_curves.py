"""Gamry Framework curves beyond power charge and discharge: open-circuit potential and overload flags."""

import pytest

import bds

# Header and table layout of a Reference 3000 CORPOT file in Battery Data Commons bdc_000402 (shortened).
CORPOT = (
    "EXPLAIN\nTAG\tCORPOT\nTITLE\tLABEL\tOpen Circuit Potential\tTest Identifier\n"
    "PSTAT\tPSTAT\tREF3000-25140\tPotentiostat\n"
    "CURVE\tTABLE\t3\n"
    "\tPt\tT\tVf\tVm\tAch\tOver\tTemp\n"
    "\t#\ts\tV vs. Ref.\tV\tV\tbits\tdeg C\n"
    "\t0\t1.01\t2.10434E+000\t2.10434E+000\t5.68878E-004\t..........a\t-327.67\n"
    "\t1\t2.02\t2.10454E+000\t2.11496E+000\t5.74745E-004\t..........a\t-327.67\n"
    "\t2\t3.03\t2.10578E+000\t2.12471E+000\t5.63728E-004\t..........a\t-327.67\n"
)


def test_open_circuit_potential_curve_is_read_with_zero_current(tmp_path):
    raw = tmp_path / "SAFT_CU0_T0_SOC0_OCP.DTA"
    raw.write_text(CORPOT, encoding="utf-8")

    frame, report = bds.read_with_report(raw)

    assert report.cycler == "gamry"
    assert report.validation.valid
    assert frame["voltage_v"].to_list() == pytest.approx([2.10434, 2.10454, 2.10578])
    assert frame["current_a"].to_list() == [0.0, 0.0, 0.0]
    current = next(p for p in report.provenance if p.column == "current_a")
    assert (current.source, current.transform) == (
        "TAG CORPOT",
        "open-circuit potential curve: no current flows",
    )
    assert report.metadata["gamry_thermocouple"] == "not attached"
    # Position 11 flags the auxiliary input only: recorded, not reported as a cell overload.
    assert report.metadata["gamry_overloads"] == {"cell_records": 0, "position_counts": {"11:a": 3}}
    assert not any("overload" in warning for warning in report.warnings)


def test_power_curve_overloads_of_the_cell_are_reported(tmp_path):
    raw = tmp_path / "charge.DTA"
    raw.write_text(
        "EXPLAIN\nTAG\tPWR800_CHARGE\nCURVE\tTABLE\t2\n"
        "\tPt\tT\tVf\tIm\tPwr\tOver\tTemp\n\t#\ts\tV\tA\tW\tbits\tdeg C\n"
        "\t0\t1\t3.78853\t3.91455\t14.8304\t...h......a\t-3.27672E+002\n"
        "\t1\t2\t3.79519\t3.91449\t14.8563\t..........a\t-3.27672E+002\n",
        encoding="utf-8",
    )

    _frame, report = bds.read_with_report(raw)

    assert report.metadata["gamry_overloads"] == {"cell_records": 1, "position_counts": {"4:h": 1, "11:a": 2}}
    assert report.metadata["gamry_thermocouple"] == "not attached"
    assert any("1 record(s) carry overload flags" in warning for warning in report.warnings)
