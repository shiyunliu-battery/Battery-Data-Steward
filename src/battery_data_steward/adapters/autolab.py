"""Metrohm Autolab NOVA exports: impedance sweeps, and the charge and rest records around them.

NOVA names the working-electrode signals ``WE.`` in its workbooks and ``WE(1).`` in its text files. Checked against the
PGSTAT302N workbooks in Battery Data Commons bdc_000441 and the PGSTAT204 text files in bdc_000217; in both, current is
positive while the cell charges. ``Current applied (A)`` keeps the last set point through a rest, so the current is read
from the measured ``WE.Current (A)``. ``WE(1).Charge (C)`` is the net charge of one measurement: a file to which
several measurements were written repeats its header row, and the counter starts again there.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import polars as pl

from ..reports import DetectionResult
from .base import AdapterResult
from .counters import add_counter, counter_values
from .generic import GenericAdapter

_CHARGE = "WE(1).Charge (C)"
_TEXT_IMPEDANCE = ("Frequency (Hz)", "Z' (\u03a9)", "-Z'' (\u03a9)", "-Phase (\u00b0)")


class AutolabAdapter(GenericAdapter):
    id = "autolab"
    display_name = "Metrohm Autolab NOVA"
    extensions = (".xlsx", ".xls", ".csv", ".txt")
    raw_current_sign = "charge-positive"
    column_aliases = {
        "record_index": ("Index",),
        "test_time_s": ("Time (s)",),
        "voltage_v": ("WE.Potential (V)", "WE(1).Potential (V)"),
        "current_a": ("WE.Current (A)", "WE(1).Current (A)"),
    }

    def sniff(self, path: Path, sample: str) -> DetectionResult:
        if "WE.Z' (" in sample and "Frequency (Hz)" in sample:
            return DetectionResult(self.id, 0.95, "NOVA impedance columns of the working electrode (WE.)")
        for electrode in ("WE.", "WE(1)."):
            if f"{electrode}Potential (V)" in sample and f"{electrode}Current (A)" in sample:
                return DetectionResult(
                    self.id, 0.95, f"NOVA potential and current of the working electrode ({electrode})"
                )
        if all(column in sample for column in _TEXT_IMPEDANCE):
            return DetectionResult(self.id, 0.9, "NOVA impedance columns of a text export")
        return DetectionResult(self.id, 0.0, "no NOVA working-electrode columns")

    def normalize(self, raw: pl.DataFrame, **kwargs: Any) -> AdapterResult:
        result = super().normalize(raw, **kwargs)
        if _CHARGE in result.metadata["unmapped_columns"]:
            decimal = (kwargs.get("profile") or {}).get("decimal_separator")
            add_counter(
                result,
                raw,
                _CHARGE,
                "source_capacity_ah",
                values=counter_values(raw, _CHARGE, decimal) / 3600,
                transform="net charge of the measurement, C / 3600; it starts again with each measurement in the file",
            )
        return result
