"""Impedance logs of the Hioki BT4560 battery meter. Checked against Battery Data Commons bdc_000050.

The meter returns R, X, V, T and its range at each frequency. The column names are those of the dataset's logging
software; it is not known whether Hioki's own application writes the same ones."""

from __future__ import annotations

import re
from pathlib import Path

from ..reports import DetectionResult
from .generic import GenericAdapter

_COLUMNS = ["frequency(hz)", "r(ohm)", "x(ohm)", "v(v)", "t(degc)", "range(ohm)"]


class HiokiAdapter(GenericAdapter):
    id = "hioki"
    display_name = "Hioki BT4560 impedance log"
    extensions = (".csv", ".xlsx")

    def sniff(self, path: Path, sample: str) -> DetectionResult:
        for line in sample.splitlines()[:5]:
            cells = [cell.strip().lower().replace(" ", "") for cell in re.split(r"[,;\t]", line)]
            if [cell for cell in cells if cell] == _COLUMNS:
                return DetectionResult(self.id, 0.9, "BT4560 measurement columns with the meter range")
        return DetectionResult(self.id, 0.0, "no BT4560 measurement columns")
