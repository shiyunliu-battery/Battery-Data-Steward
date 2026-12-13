from pathlib import Path

import pytest

import bds

EXCERPT = Path(__file__).parent / "fixtures" / "elektro_automatik" / "psb-log-excerpt.csv"


def test_ea_log_values_lose_their_units_and_keep_them_in_provenance():
    assert bds.detect(EXCERPT).cycler == "elektro-automatik"

    data, report = bds.read_with_report(EXCERPT)

    assert report.validation.valid
    assert report.metadata["source_context"]["units"]["I actual"] == "A"
    units = {item.column: (item.source, item.source_unit) for item in report.provenance}
    assert units["voltage_v"] == ("U actual", "V")
    assert units["power_w"] == ("P actual", "W")
    assert data["power_w"][0] == pytest.approx(157.0)
    assert data["test_time_s"].head(3).to_list() == pytest.approx([0.0, 0.484, 0.973])


def test_actual_current_is_signed_as_exported():
    data, report = bds.read_with_report(EXCERPT)

    assert data["current_a"][0] == pytest.approx(34.9)
    assert data["current_a"][-1] == pytest.approx(0.0)  # "-0,0A" once the DC terminal is off
    evidence = report.metadata["current_sign_normalization"]["evidence"]
    assert evidence == "EA log: I actual is signed, negative in sink (EL) operation"
