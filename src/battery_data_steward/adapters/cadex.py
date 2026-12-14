"""Cadex battery tester graph data exported as tab-separated text.

The column row is ``Time, Status code, Status category, Status color, Pgm code, Pgm step, Pgm para, Pgm cycle, mV,
mA, Temperature, Duration, Charge count, Discharge count, Capacity`` followed by the analog and digital inputs and
outputs. ``Time`` carries no unit. It is read in minutes: the C8000 User Manual draws the test-record graph, which
section 3.6.3.16 exports, over time in minutes, and in the exports ``Duration`` counts the same clock in whole
seconds (``Duration`` = 60 ``Time`` within a second). ``mA`` is signed, charge positive. ``Capacity`` is the analyser's capacity reading as a percentage
of the rated capacity (it runs from 0 to about 100 over each full discharge), not a charge, so it is read under
the name ``Capacity (%)`` and not mapped. Checked against the CALCE CS2 cells that CALCE tested on a
Cadex tester (Battery Data Commons bdc_000002).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..exceptions import UnsupportedFormatError
from ..io import read_table_with_metadata
from ..reports import DetectionResult
from .base import AdapterResult
from .generic import GenericAdapter

_COLUMNS = ("Time", "Status code", "Status category", "Status color", "Pgm code", "Pgm step")
# Unit-less headers whose units the exports establish; the names carry the unit so the readings are not misread.
_RENAMED = {"Time": "Time (min)", "Capacity": "Capacity (%)"}


class CadexAdapter(GenericAdapter):
    id = "cadex"
    display_name = "Cadex"
    support_tier = "fixture-backed"
    evidence_tier = "unit-test-backed"
    raw_current_sign = "charge-positive"
    extensions = (".txt",)
    column_aliases = {
        "test_time_s": (_RENAMED["Time"],),
        "voltage_v": ("mV",),
        "current_a": ("mA",),
        "step_index": ("Pgm step",),
    }

    def sniff(self, path: Path, sample: str) -> DetectionResult:
        first = sample.splitlines()[0].lower() if sample else ""
        columns = tuple(column.lower() for column in _COLUMNS)
        if path.suffix.lower() in self.extensions and tuple(first.split("\t")[: len(columns)]) == columns:
            return DetectionResult(self.id, 0.95, "Cadex graph-data column row")
        return DetectionResult(self.id, 0.0, "Cadex graph-data column row not found")

    def read_raw_with_metadata(self, path: Path, options: dict[str, Any] | None = None) -> AdapterResult:
        table = read_table_with_metadata(path, options=options)
        if tuple(table.data.columns[: len(_COLUMNS)]) != _COLUMNS:
            raise UnsupportedFormatError(f"{path.name}: expected the Cadex graph-data columns {_COLUMNS}.")
        metadata = dict(table.metadata)
        metadata["source_context"] = {
            "source_file": path.name,
            "layout": "Cadex graph data: tab-separated column row, one record per line",
            "renamed_columns": {
                source: name for source, name in _RENAMED.items() if source in table.data.columns
            },
        }
        return AdapterResult(table.data.rename(_RENAMED, strict=False), metadata=metadata)
