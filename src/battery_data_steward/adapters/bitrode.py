"""Bitrode VisuaLCN CSV exports.

An optional block of ``key, value`` lines (Test Name, Test Date, Program Name, Module Description, ...) precedes the
column row ``Total Time,Cycle,Loop Counter #1,...``; the last line states the number of data lines. Bitrode does not
publish the export format; the column choice follows the DATTES toolbox of the laboratory that published the
checked exports (Instantaneous Volts and Amps). Checked against the FTV exports in Battery Data Commons
(bdc_000011, bdc_000012): current is signed, positive in LCHR (charge) and negative in LDCH (discharge) records.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import polars as pl

from ..exceptions import UnsupportedFormatError
from ..io import read_table_with_metadata
from ..reports import DetectionResult
from .base import AdapterResult
from .counters import discharge_counters_as_magnitudes
from .generic import GenericAdapter
from .preamble import read_preamble

_COLUMN_ROW = "total time,cycle,loop counter #1"
_AUXILIARY = ("Cell Voltage A", "Temperature A", "Digital Input A", "Digital Output A", "Unassigned A")


class BitrodeAdapter(GenericAdapter):
    id = "bitrode"
    display_name = "Bitrode VisuaLCN"
    support_tier = "fixture-backed"
    evidence_tier = "public-fixture-backed"
    extensions = (".csv",)
    raw_current_sign = "charge-positive"
    column_aliases = {
        "test_time_s": ("Total Time",),
        "step_time_s": ("Step time",),
        "power_w": ("Instantaneous Watts",),
        "charge_capacity_ah": ("Amp Hours Charge",),
        "discharge_capacity_ah": ("Amp Hours Discharge",),
        "charge_energy_wh": ("Watt Hours Charge",),
        "discharge_energy_wh": ("Watt Hours Discharge",),
    }

    def sniff(self, path: Path, sample: str) -> DetectionResult:
        if path.suffix.lower() in self.extensions and any(
            line.lower().startswith(_COLUMN_ROW) for line in sample.splitlines()[:40]
        ):
            return DetectionResult(self.id, 0.95, "VisuaLCN column row")
        return DetectionResult(self.id, 0.0, "VisuaLCN column row not found")

    def read_raw_with_metadata(self, path: Path, options: dict[str, Any] | None = None) -> AdapterResult:
        table = read_table_with_metadata(path, options=options)
        data = table.data
        if not {"Total Time", "Instantaneous Amps", "Instantaneous Volts", "Mode"} <= set(data.columns):
            raise UnsupportedFormatError(
                f"{path.name}: expected a VisuaLCN column row starting {_COLUMN_ROW!r}."
            )
        metadata = dict(table.metadata)
        context = metadata.setdefault("source_context", {})
        context.update(
            {
                "information": read_preamble(
                    path, table.metadata["header_row"], encoding=table.metadata["encoding"], separator=","
                ),
                "constant_auxiliary_channels": {
                    column: data[column][0]
                    for column in data.columns
                    if column.startswith(_AUXILIARY) and data.height > 1 and data[column].n_unique() == 1
                },
                "source_file": path.name,
                "layout": "VisuaLCN CSV: information lines, column row, records, data-line count",
            }
        )
        metadata["accumulator_reset_scope"] = "test"
        metadata["raw_current_sign"] = self.raw_current_sign
        metadata["current_sign_basis"] = "VisuaLCN export: Instantaneous Amps is signed, charge positive"
        return AdapterResult(data, warnings=_check_sign_against_mode(data), metadata=metadata)

    def normalize(self, raw: pl.DataFrame, **kwargs: Any) -> AdapterResult:
        result = super().normalize(raw, **kwargs)
        discharge_counters_as_magnitudes(result)
        return result


def _check_sign_against_mode(data: pl.DataFrame) -> list[str]:
    """Count charge (…CHR) records with negative current and discharge (…DCH) records with positive current."""
    mode = pl.col("Mode").cast(pl.Utf8).str.strip_chars()
    current = pl.col("Instantaneous Amps").cast(pl.Float64, strict=False)
    contrary = data.filter(
        (mode.str.ends_with("CHR") & (current < 0)) | (mode.str.ends_with("DCH") & (current > 0))
    )
    if contrary.is_empty():
        return []
    return [
        f"VisuaLCN current: {contrary.height} charge or discharge record(s) have the opposite sign to their Mode."
    ]
