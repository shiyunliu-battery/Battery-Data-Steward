"""The conversion report says what each value of the direction column was read as."""

from pathlib import Path

import bds

FIXTURE = Path(__file__).parent / "fixtures" / "maccor" / "tab_export.txt"


def _labels(report):
    return report.metadata["current_sign_normalization"]["direction_labels"]


def test_direction_labels_list_each_value_with_its_reading():
    _, report = bds.read_with_report(FIXTURE, strict=False, current_sign="charge-positive")
    labels = _labels(report)
    assert labels["column"] == "MD"
    by_value = {v["value"]: v for v in labels["values"]}
    assert by_value["C"]["direction"] == "charge"
    assert by_value["D"]["direction"] == "discharge"
    assert sum(v["rows"] for v in labels["values"]) == report.metadata["output_rows"]
    assert "not the tester's documentation" in labels["basis"]


def test_unclassified_label_is_listed_without_a_direction(tmp_path):
    text = FIXTURE.read_text().splitlines()
    text.append("4\t1\t3\t0d 00:00:30\t0d 00:00:00\t0\t0\t0.000\t3.205\tSBr\t05/21/2026 9:00:30 AM")
    path = tmp_path / "with_unknown_label.txt"
    path.write_text("\n".join(text) + "\n")
    _, report = bds.read_with_report(path, strict=False, current_sign="charge-positive")
    unknown = next(v for v in _labels(report)["values"] if v["value"] == "SBr")
    assert unknown["direction"] is None
    assert unknown["rows"] == 1
    assert unknown["nonzero_current_rows"] == 0
