"""EA Elektro-Automatik log files (EA Power Control "Logging" and the device's USB logging).

Both write the same layout (PSB 10000 manual, section 3.5.8.4): set values, actual values, ``Output/Input``,
``Device mode``, ``Error`` and ``Time``, separated by semicolons (European format) or commas (US format). By
default every value carries its unit (``4,53V``, ``0035,0A``) and ``N/A`` marks a value that does not apply. The
actual current and power are signed: negative values belong to sink operation (EL), where the device works as a
load (PSB 10000 manual, section 1.9.6.1). With the battery as the device under test, current is thus charge positive.
Checked against the EA-PSB 10000 export in Battery Data Commons (bdc_000397).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import polars as pl

from ..exceptions import UnsupportedFormatError
from ..io import read_table_with_metadata
from ..reports import DetectionResult
from .base import AdapterResult
from .generic import GenericAdapter

_REQUIRED = {"U actual", "I actual", "Device mode", "Time"}
_VALUE = re.compile(r"^\s*(?P<number>[+-]?\d+(?:[.,]\d+)?)\s*(?P<unit>[a-zA-ZΩ]*)\s*$")


def _header_cells(line: str) -> set[str]:
    return {cell.strip() for cell in re.split(r"[;,]", line)}


class ElektroAutomatikAdapter(GenericAdapter):
    id = "elektro-automatik"
    display_name = "EA Elektro-Automatik log"
    support_tier = "fixture-backed"
    evidence_tier = "public-fixture-backed"
    extensions = (".csv",)
    raw_current_sign = "charge-positive"
    column_aliases = {
        "voltage_v": ("U actual",),
        "current_a": ("I actual",),
        "power_w": ("P actual",),
        "test_time_s": ("Time",),
    }

    def sniff(self, path: Path, sample: str) -> DetectionResult:
        first = sample.splitlines()[0] if sample else ""
        if path.suffix.lower() in self.extensions and _header_cells(first) >= _REQUIRED:
            return DetectionResult(self.id, 0.95, "EA log columns (actual values, device mode, time)")
        return DetectionResult(self.id, 0.0, "EA log header not found")

    def read_raw_with_metadata(self, path: Path, options: dict[str, Any] | None = None) -> AdapterResult:
        table = read_table_with_metadata(path, options=options)
        data = table.data
        if not set(data.columns) >= _REQUIRED:
            raise UnsupportedFormatError(f"{path.name}: expected EA log columns {sorted(_REQUIRED)}.")
        units: dict[str, str] = {}
        values = {}
        for column in data.columns:
            if column in {"Time", "R mode", "Output/Input", "Device mode", "Error"} or not column:
                continue
            numbers, found = [], set()
            for cell in data[column].cast(pl.Utf8).to_list():
                match = _VALUE.match(cell or "")
                numbers.append(float(match["number"].replace(",", ".")) if match else None)
                if match and match["unit"]:
                    found.add(match["unit"])
            if len(found) > 1:
                raise UnsupportedFormatError(
                    f"{path.name}: column {column!r} mixes the units {sorted(found)}."
                )
            if found:
                units[column] = found.pop()
            values[column] = pl.Series(column, numbers, dtype=pl.Float64)
        for column, unit in units.items():
            expected = {"U": "V", "I": "A", "P": "W", "R": "Ω"}.get(column[0])
            if expected and unit != expected:
                raise UnsupportedFormatError(
                    f"{path.name}: column {column!r} states {unit!r}, expected {expected!r}."
                )
        data = data.with_columns(values.values()).drop([column for column in data.columns if not column])
        metadata = dict(table.metadata)
        metadata["source_context"] = {
            "units": units,
            "source_file": path.name,
            "layout": "EA log: set and actual values with units, DC terminal state, regulation mode, alarm, time",
            "time": "Time is the clock time of the PC log or, for USB logging, the time since logging started",
        }
        metadata["raw_current_sign"] = self.raw_current_sign
        metadata["current_sign_basis"] = "EA log: I actual is signed, negative in sink (EL) operation"
        return AdapterResult(data, metadata=metadata)

    def process(self, path: Path, **kwargs: Any) -> AdapterResult:
        result = super().process(path, **kwargs)
        units = result.metadata["source_context"]["units"]
        for item in result.provenance:
            if item.source in units and item.source_unit is None:
                item.source_unit = units[item.source]
        return result
