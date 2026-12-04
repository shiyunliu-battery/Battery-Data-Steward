from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import bds
from battery_data_steward.validation import validate

FIXTURE_ROOT = Path(__file__).parent / "fixtures"


def _fixture_cases() -> list[tuple[Path, dict]]:
    cases: list[tuple[Path, dict]] = []
    for manifest in sorted(FIXTURE_ROOT.glob("*/manifest.jsonl")):
        for line in manifest.read_text(encoding="utf-8").splitlines():
            if line.strip():
                cases.append((manifest.parent, json.loads(line)))
    return cases


@pytest.mark.parametrize(
    ("fixture_dir", "case"),
    _fixture_cases(),
    ids=lambda value: value.get("name", str(value)) if isinstance(value, dict) else value.name,
)
def test_public_fixture_converts_and_validates(fixture_dir: Path, case: dict):
    source = fixture_dir / case["input"]

    detected = bds.detect(source)
    df, report = bds.read_with_report(
        source,
        cycler=case.get("cycler_arg", "auto"),
        current_sign=case.get("current_sign", "charge-positive"),
        repair_policy=case.get("repair_policy", "warn"),
        strict=False,
    )
    validation = validate(df, strict=False)

    assert detected.cycler == case["expected_cycler"]
    assert report.cycler == case["expected_cycler"]
    assert report.support_tier in {"fixture-backed", "best_effort"}
    assert report.raw_rows is None or report.raw_rows >= case["min_rows"]
    assert df.height >= case["min_rows"]
    assert validation.valid
    for column in case["required_columns"]:
        assert column in df.columns
    assert df["test_time_s"].to_list()[0] == pytest.approx(case["expected_first_time"])


def test_ec_lab_capacity_column_does_not_hide_cycling_data():
    # Header and first 20 records of the 5 °C pseudo-OCV EC-Lab export
    # 050822_0955_BUGE190_5deg_CCCV_long_06_MB_C01.mpt in the public dataset
    # https://doi.org/10.57745/R9Y6UR (bdc_000007, Etalab 2.0).
    source = FIXTURE_ROOT / "biologic" / "bugesamsung-cccv.mpt"
    assert bds.detect_kind(source).kind == "timeseries"
    rows, report = bds.read_with_report(source, keep_raw=True)
    assert rows.height == 20
    assert report.cycler == "biologic" and report.validation.valid
    assert "" not in report.metadata["raw_columns"]
    assert "raw:" not in rows.columns


def test_fixture_cli_convert_writes_report(tmp_path):
    source = FIXTURE_ROOT / "neware" / "flat.csv"
    output = tmp_path / "neware.bdf.csv"
    report = tmp_path / "report.json"

    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "battery_data_steward.cli",
            "convert",
            str(source),
            str(output),
            "--cycler",
            "auto",
            "--report",
            str(report),
        ],
        text=True,
        capture_output=True,
        check=True,
    )

    stdout_report = json.loads(run.stdout)
    saved_report = json.loads(report.read_text(encoding="utf-8"))
    assert output.exists()
    assert stdout_report["cycler"] == "neware"
    assert stdout_report["encoding"] == "utf-8-sig"
    assert stdout_report["delimiter"] == ","
    assert stdout_report["header_row"] == 0
    assert saved_report["unmapped_columns"] == stdout_report["unmapped_columns"]
