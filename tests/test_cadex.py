"""Cadex graph data. CALCE does not license its CS2 exports for redistribution, so the file here is written with
the same column row and invented readings: a constant-voltage charge tail, then a constant-current discharge."""

import pytest

import bds

COLUMNS = (
    "Time\tStatus code\tStatus category\tStatus color\tPgm code\tPgm step\tPgm para\tPgm cycle\tmV\tmA\t"
    "Temperature\tDuration\tCharge count\tDischarge count\tCapacity\tAnalog input 1\tDigital input 1\t"
)
RECORDS = (
    (0.0, 1, 4200, 300, 0, 0),
    (1.0, 1, 4200, 250, 60, 0),
    (2.0, 2, 4000, -550, 120, 0),
    (3.0, 2, 3950, -550, 180, 1),
)


@pytest.fixture
def export(tmp_path):
    lines = [COLUMNS]
    for minutes, step, mv, ma, seconds, capacity in RECORDS:
        lines.append(
            f"{minutes:.6f}\t8\t3\t3\t0\t{step}\t2\t2\t{mv}\t{ma}\t20\t{seconds}\t1\t{step - 1}\t{capacity}\t0\t0\t"
        )
    path = tmp_path / "cell_1_01_10.txt"
    path.write_text("\n".join(lines) + "\n")
    return path


def test_graph_data_is_detected_and_read_in_si_units(export):
    assert bds.detect(export).cycler == "cadex"
    assert bds.detect_kind(export).kind == "timeseries"

    data, report = bds.read_with_report(export)

    assert report.validation.valid
    assert data["test_time_s"].to_list() == [0.0, 60.0, 120.0, 180.0]  # Time is in minutes
    assert data["voltage_v"].to_list() == pytest.approx([4.2, 4.2, 4.0, 3.95])
    assert data["current_a"].to_list() == pytest.approx([0.3, 0.25, -0.55, -0.55])
    assert report.metadata["current_sign_normalization"]["effective_sign"] == "charge-positive"


def test_the_capacity_percentage_is_not_read_as_a_charge(export):
    data, report = bds.read_with_report(export)

    assert not [column for column in data.columns if "capacity" in column]
    assert report.metadata["source_context"]["renamed_columns"] == {
        "Time": "Time (min)",
        "Capacity": "Capacity (%)",
    }
