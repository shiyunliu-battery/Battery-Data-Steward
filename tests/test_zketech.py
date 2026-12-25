from pathlib import Path

import pytest

import bds

EXCERPT = Path(__file__).parent / "fixtures" / "zketech" / "eb-tester-excerpt.csv"


def test_eb_tester_csv_is_detected_with_its_information_block():
    assert bds.detect(EXCERPT).cycler == "zketech"
    assert bds.detect_kind(EXCERPT).kind == "timeseries"

    data, report = bds.read_with_report(EXCERPT)

    assert report.validation.valid
    information = {item["key"]: item["value"] for item in report.metadata["source_context"]["information"]}
    assert information["Device"] == "EBD-A20H"
    assert information["Mode"] == "D-CC  0.12A  2.00V"
    assert information["Capacity"] == "633mAh"
    assert data["voltage_v"][0] == pytest.approx(3.329)


def test_discharge_mode_signs_the_current_magnitude():
    data, report = bds.read_with_report(EXCERPT)

    assert data["current_a"][2] == pytest.approx(-0.12)
    assert data["current_a"].max() <= 0
    assert (
        report.metadata["current_sign_normalization"]["evidence"]
        == "EB Tester Mode 'D-CC': Cur(A) is a magnitude"
    )


@pytest.mark.parametrize(("mode", "first_current"), [("C-CC", 0.12), ("CP", 0.12)])
def test_charge_or_unstated_mode(tmp_path, mode, first_current):
    path = tmp_path / "eb.csv"
    path.write_text(EXCERPT.read_text().replace("Mode:D-CC", f"Mode:{mode}"))

    data, report = bds.read_with_report(path, strict=False)

    assert data["current_a"][2] == pytest.approx(first_current)
    unverified = any("direction of Cur(A) is unverified" in warning for warning in report.warnings)
    assert unverified == (mode == "CP")


def test_the_sign_is_recorded_on_the_current_column():
    _, report = bds.read_with_report(EXCERPT)

    (current,) = [item for item in report.provenance if item.column == "current_a"]
    assert current.source == "Cur(A)"
    assert "flipped from discharge-positive" in current.transform and "D-CC" in current.transform
