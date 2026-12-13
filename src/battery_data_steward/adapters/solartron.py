"""Solartron MultiStat workbooks (1470E CellTest systems).

MultiStat exports a project as a workbook: a ``File List`` sheet names the data files of the run in order, and each
data file is a sheet that opens with a ``Begin Header: MultiStat_DCData_1.0`` block (file comments, cell information,
potentiostat and experiment settings, and the column names) followed by the records. The current column is named as
a density (``I(A/cm2)``); with a surface area of 0 no normalisation applies and the values are amperes. Solartron
does not publish the export format; checked against the 1470E exports in Battery Data Commons (bdc_000389), where
records sit at the experiment's Charge CC and -Discharge CC set points (charge positive).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import polars as pl

from ..exceptions import UnsupportedFormatError
from ..io import excel_sheet_names
from ..reports import DetectionResult
from .base import AdapterResult
from .generic import GenericAdapter

_FILE_LIST = "File List"
_SET_POINT_TOLERANCE = 0.02


def _header(rows: list[list[Any]]) -> tuple[dict[str, str], list[str], int]:
    """Settings, column names and first record row of one MultiStat data sheet."""
    settings: dict[str, str] = {}
    columns: list[str] = []
    for index, row in enumerate(rows):
        first = str(row[0]).strip()
        if first.startswith("End Header"):
            return settings, columns, index + 1
        key, colon, value = first.partition(":")
        if colon and not key.startswith(("Begin", "End")):
            settings[key.strip()] = value.strip()
        elif first.startswith("T(") and len(row) > 2:
            columns = [str(cell).strip() for cell in row if str(cell).strip() not in {"", "nan"}]
    raise UnsupportedFormatError("MultiStat data sheet has no 'End Header' line.")


class SolartronAdapter(GenericAdapter):
    id = "solartron"
    display_name = "Solartron MultiStat"
    support_tier = "fixture-backed"
    evidence_tier = "public-fixture-backed"
    extensions = (".xlsx", ".xls")
    raw_current_sign = "charge-positive"
    column_aliases = {"test_time_s": ("T(Seconds)",), "voltage_v": ("E(V)",), "current_a": ("I(A)",)}

    def sniff(self, path: Path, sample: str) -> DetectionResult:
        if path.suffix.lower() in self.extensions:
            try:
                names = excel_sheet_names(path)
            except Exception:
                names = []
            if names[:1] == [_FILE_LIST] and any(name.startswith("Run") for name in names[1:]):
                return DetectionResult(self.id, 0.9, "MultiStat File List and run sheets")
        return DetectionResult(self.id, 0.0, "MultiStat workbook sheets not found")

    def read_raw_with_metadata(self, path: Path, options: dict[str, Any] | None = None) -> AdapterResult:
        import pandas as pd

        sheets = {
            str(name): frame.fillna("").values.tolist()
            for name, frame in pd.read_excel(path, sheet_name=None, header=None, dtype=object).items()
        }
        listing = sheets[_FILE_LIST]
        start = next((i for i, row in enumerate(listing) if row[:2] == ["Name", "Run"]), None)
        if start is None:
            raise UnsupportedFormatError(f"{path.name}: the File List sheet has no 'Name, Run' row.")
        fields = [str(cell) for cell in listing[start]]
        entries = [dict(zip(fields, row, strict=True)) for row in listing[start + 1 :] if row[0]]
        frames, files = [], []
        for entry in entries:
            rows = sheets[str(entry["Name"])]
            settings, columns, first = _header(rows)
            if columns[:3] != ["T(Seconds)", "E(V)", "I(A/cm2)"]:
                raise UnsupportedFormatError(
                    f"{path.name}: sheet {entry['Name']!r} has the columns {columns}."
                )
            area = float(settings.get("Surface Area") or 0)
            if area not in (0.0, 1.0):
                raise UnsupportedFormatError(
                    f"{path.name}: sheet {entry['Name']!r} normalises current to a surface area of {area} cm2; "
                    "map the current with an explicit profile."
                )
            values = [row[:3] for row in rows[first:] if str(row[0]).strip() != ""]
            frame = pl.DataFrame(values, schema=["T(Seconds)", "E(V)", "I(A)"], orient="row").cast(pl.Float64)
            frames.append(frame.with_columns(pl.lit(str(entry["Name"])).alias("MultiStat File")))
            files.append(
                {
                    "sheet": str(entry["Name"]),
                    "experiment": str(entry["Exp Type"]),
                    "start": str(entry["Time"]),
                    "rows": frame.height,
                    "charge_cc_a": settings.get("Charge CC"),
                    "discharge_cc_a": settings.get("Discharge CC"),
                }
            )
        data = pl.concat(frames)
        warnings = _check_sign_against_set_points(data, files)
        metadata = {
            "source_format": path.suffix.lower().lstrip("."),
            "backend": "pandas",
            "sheet_names": list(sheets),
            "selected_sheets": [file["sheet"] for file in files],
            "raw_rows": data.height,
            "raw_columns": data.columns,
            "source_context": {
                "files": files,
                "current_column": "I(A/cm2) read as amperes: the surface area is 0 (no normalisation)",
                "source_file": path.name,
                "layout": "MultiStat workbook: File List sheet and one sheet per data file with a header block",
            },
            "raw_current_sign": self.raw_current_sign,
            "current_sign_basis": "MultiStat DC data: I is signed, charge positive",
        }
        return AdapterResult(data, warnings=warnings, metadata=metadata)


def _check_sign_against_set_points(data: pl.DataFrame, files: list[dict[str, Any]]) -> list[str]:
    """Count records at the negative of the Charge CC set point or at the positive Discharge CC set point."""
    contrary = 0
    for file in files:
        if file["charge_cc_a"] is None or file["discharge_cc_a"] is None:
            continue
        charge, discharge = float(file["charge_cc_a"]), float(file["discharge_cc_a"])
        if abs(charge - discharge) <= _SET_POINT_TOLERANCE * max(charge, discharge):
            continue
        current = data.filter(pl.col("MultiStat File") == file["sheet"])["I(A)"]
        for target in (-charge, discharge):
            contrary += int(((current - target).abs() <= _SET_POINT_TOLERANCE * abs(target)).sum())
    if not contrary:
        return []
    return [
        f"MultiStat current: {contrary} record(s) sit at a set point with the opposite sign to its direction."
    ]
