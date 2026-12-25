"""Metrohm Autolab NOVA exports: impedance sweeps, and the charge and rest records around them.

NOVA names the working-electrode signals ``WE.``. Checked against the PGSTAT302N workbooks in Battery Data
Commons (bdc_000441), where current is positive while the cell charges. ``Current applied (A)`` keeps the last
set point through a rest, so the current is read from the measured ``WE.Current (A)``.
"""

from __future__ import annotations

from pathlib import Path

from ..reports import DetectionResult
from .generic import GenericAdapter


class AutolabAdapter(GenericAdapter):
    id = "autolab"
    display_name = "Metrohm Autolab NOVA"
    extensions = (".xlsx", ".xls", ".csv", ".txt")
    raw_current_sign = "charge-positive"
    column_aliases = {
        "record_index": ("Index",),
        "test_time_s": ("Time (s)",),
        "voltage_v": ("WE.Potential (V)",),
        "current_a": ("WE.Current (A)",),
    }

    def sniff(self, path: Path, sample: str) -> DetectionResult:
        if "WE.Z' (" in sample and "Frequency (Hz)" in sample:
            return DetectionResult(self.id, 0.95, "NOVA impedance columns of the working electrode (WE.)")
        if "WE.Potential (V)" in sample and "WE.Current (A)" in sample:
            return DetectionResult(self.id, 0.95, "NOVA potential and current of the working electrode (WE.)")
        return DetectionResult(self.id, 0.0, "no NOVA working-electrode columns")
