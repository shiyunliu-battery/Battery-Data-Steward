"""ZKETECH EB Tester Software CSV data ("Save Data").

The file opens with an information block between two dashed banner lines (Device, Mode, Begin Volt, Cutoff Volt,
Capacity, Energy, Avg Volt, Title; EB Tester Software User Manual V1.8.5, section 5.4), followed by the columns
``Time(S),Cur(A),Vol(V)``. ``Cur(A)`` is a magnitude. The test mode gives its direction: ``D-`` modes discharge
(the EBD series are electronic loads), ``C-`` modes charge. Checked against the EBD-A20H exports in Battery Data
Commons (bdc_000050, bdc_000402).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..exceptions import UnsupportedFormatError
from ..io import read_table_with_metadata
from ..reports import DetectionResult
from .base import AdapterResult
from .generic import GenericAdapter
from .preamble import read_preamble

_BANNER = "ebtestersoftware"
_COLUMNS = ("Time(S)", "Cur(A)", "Vol(V)")
_DIRECTION = {"D-": "discharge-positive", "C-": "charge-positive"}


class ZketechAdapter(GenericAdapter):
    id = "zketech"
    display_name = "ZKETECH EB Tester Software"
    support_tier = "fixture-backed"
    evidence_tier = "public-fixture-backed"
    extensions = (".csv",)
    column_aliases = {"test_time_s": ("Time(S)",), "current_a": ("Cur(A)",), "voltage_v": ("Vol(V)",)}

    def sniff(self, path: Path, sample: str) -> DetectionResult:
        lines = [line.strip().lower().replace(" ", "") for line in sample.splitlines()[:15]]
        column_row = ",".join(_COLUMNS).lower()
        if path.suffix.lower() in self.extensions and lines and _BANNER in lines[0] and column_row in lines:
            return DetectionResult(self.id, 0.95, "EB Tester Software banner and column row")
        return DetectionResult(self.id, 0.0, "EB Tester Software banner not found")

    def read_raw_with_metadata(self, path: Path, options: dict[str, Any] | None = None) -> AdapterResult:
        table = read_table_with_metadata(path, options=options)
        if tuple(table.data.columns[:3]) != _COLUMNS:
            raise UnsupportedFormatError(f"{path.name}: expected the EB Tester Software columns {_COLUMNS}.")
        information = [
            entry
            for entry in read_preamble(
                path, table.metadata["header_row"], encoding=table.metadata["encoding"], separator=":"
            )
            if not entry["key"].startswith("-")
        ]
        metadata = dict(table.metadata)
        metadata["source_context"] = {
            "information": information,
            "source_file": path.name,
            "layout": "EB Tester Software CSV: information block between banner lines, column row, records",
        }
        mode = next((entry["value"] for entry in information if entry["key"] == "Mode"), "")
        sign = _DIRECTION.get(mode[:2].upper())
        warnings = []
        if sign:
            metadata["raw_current_sign"] = sign
            metadata["current_sign_basis"] = f"EB Tester Mode {mode.split()[0]!r}: Cur(A) is a magnitude"
        else:
            warnings.append(
                f"EB Tester Mode {mode!r} does not state a charge (C-) or discharge (D-) test; "
                "the direction of Cur(A) is unverified."
            )
        return AdapterResult(table.data, warnings=warnings, metadata=metadata)
