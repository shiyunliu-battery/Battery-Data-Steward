"""Zahner Thales impedance spectra saved as an ASCII list. Checked against Battery Data Commons bdc_000080."""

from __future__ import annotations

from pathlib import Path

from ..reports import DetectionResult
from .generic import GenericAdapter


class ZahnerAdapter(GenericAdapter):
    id = "zahner"
    display_name = "Zahner Thales impedance list"
    extensions = (".txt",)

    def sniff(self, path: Path, sample: str) -> DetectionResult:
        labels = {line.partition(":")[0].rstrip(".").lower() for line in sample.splitlines()[:20]}
        if sample.lower().startswith("file.......:") and labels >= {
            "potential",
            "current",
            "lines",
            "columns",
        }:
            return DetectionResult(self.id, 0.95, "Thales information block and impedance list")
        return DetectionResult(self.id, 0.0, "no Thales information block")
