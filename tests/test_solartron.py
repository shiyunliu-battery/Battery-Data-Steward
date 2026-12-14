from pathlib import Path

import openpyxl
import pytest

import bds
from battery_data_steward.exceptions import UnsupportedFormatError

EXCERPT = Path(__file__).parent / "fixtures" / "solartron" / "multistat-excerpt.xlsx"


def test_multistat_workbook_joins_its_data_sheets_in_file_list_order():
    assert bds.detect(EXCERPT).cycler == "solartron"
    assert bds.detect_kind(EXCERPT).kind == "timeseries"

    data, report = bds.read_with_report(EXCERPT, strict=False)

    assert report.validation.valid
    files = report.metadata["source_context"]["files"]
    assert [file["experiment"] for file in files] == ["Open Circuit", "Charge Cycle", "Open Circuit"]
    assert data["test_time_s"].is_sorted()
    assert data["current_a"].max() == pytest.approx(0.625, rel=0.01)  # Charge CC set point
    assert data["current_a"].min() == pytest.approx(-1.25, rel=0.01)  # -Discharge CC set point
    assert not any("opposite sign" in warning for warning in report.warnings)


def test_current_normalised_to_an_area_is_refused(tmp_path):
    book = openpyxl.load_workbook(EXCERPT)
    sheet = book["Run01_Un1Ch2_OCV"]
    row = next(cell.row for cell in sheet["A"] if str(cell.value).strip().startswith("Surface Area"))
    sheet.cell(row=row, column=1).value = "    Surface Area:             2.5"
    path = tmp_path / "area.xlsx"
    book.save(path)

    with pytest.raises(UnsupportedFormatError, match=r"surface area of 2\.5"):
        bds.read(path, cycler="solartron")
