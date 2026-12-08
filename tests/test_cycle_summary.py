import pytest
from openpyxl import Workbook

import bds


def test_native_cycle_totals_keep_source_rows_and_units(tmp_path):
    path = tmp_path / "export.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "Cycle"
    sheet.append(("Cycle Index", "Chg Capacity(Ah)(Ah)", "Dchg Capacity(mAh)"))
    sheet.append((0, 2.1, 2040))
    sheet.append(())
    sheet.append((0, 2.0, 1980))
    book.save(path)

    data = bds.read_cycle_summary(path)
    assert data["cycle_index"].to_list() == [0, 0]
    assert data["charge_capacity_ah"].to_list() == [2.1, 2.0]
    assert data["discharge_capacity_ah"].to_list() == pytest.approx([2.04, 1.98])
    assert data["source_row"].to_list() == [2, 4]
    assert data["source_sheet"].to_list() == ["Cycle", "Cycle"]
    assert data["source_kind"].to_list() == ["neware", "neware"]


def test_author_summary_requires_an_explicit_mapping(tmp_path):
    path = tmp_path / "paper.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "cycle"
    sheet.append(("Loop", "Qd"))
    sheet.append((100, 2000))
    sheet.append((101, None))
    book.save(path)

    assert bds.read_cycle_summary(path) is None
    mapping = {"cycle_index": "Loop", "discharge_capacity_ah": "Qd"}
    data = bds.read_cycle_summary(path, sheet="cycle", columns=mapping, capacity_unit="mAh")
    assert data["discharge_capacity_ah"].to_list() == [2.0, None]
    assert data["discharge_capacity_source_unit"].to_list() == ["mAh", "mAh"]
    assert data["charge_capacity_ah"].to_list() == [None, None]
    assert data["source_kind"].to_list() == ["author", "author"]
    with pytest.raises(ValueError, match="capacity_unit"):
        bds.read_cycle_summary(path, sheet="cycle", columns=mapping)
