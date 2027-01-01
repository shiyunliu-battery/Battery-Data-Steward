"""Zahner Thales impedance spectra: the binary ``.ism`` and the ASCII list (``.txt`` or ``.csv``) saved with it.

Zahner's EIS manual names both list formats under "Autolist". The ``.csv`` list starts with a ``sep=,`` line for Excel.
Checked against Battery Data Commons bdc_000080, bdc_000361 and bdc_000412 (``.txt``), bdc_000426 (``.csv``), and
bdc_000412 and bdc_000426 (``.ism``, read by :mod:`battery_data_steward.zahner_ism`).
"""

from __future__ import annotations

import math
from pathlib import Path

from ..eis import read_eis
from ..exceptions import BatteryDataStewardError
from ..io import sample_text
from ..reports import DetectionResult
from ..zahner_ism import ism_signature
from .generic import GenericAdapter


class ZahnerAdapter(GenericAdapter):
    id = "zahner"
    display_name = "Zahner Thales impedance spectrum"
    extensions = (".txt", ".csv", ".ism")

    def sniff(self, path: Path, sample: str) -> DetectionResult:
        if path.suffix.lower() == ".ism":
            if ism_signature(path):
                return DetectionResult(self.id, 0.98, "Thales binary spectrum")
            return DetectionResult(self.id, 0.0, "not a Thales binary spectrum BDS reads, or cut short")
        lines = sample.splitlines()[:20]
        if lines and lines[0].strip().lower() == "sep=,":
            lines = lines[1:]
        labels = {line.partition(":")[0].rstrip(".").lower() for line in lines}
        if (
            lines
            and lines[0].lower().startswith("file.......:")
            and labels >= {"potential", "current", "lines", "columns"}
        ):
            return DetectionResult(self.id, 0.95, "Thales information block and impedance list")
        return DetectionResult(self.id, 0.0, "no Thales information block")


def list_of_same_spectrum(path: Path) -> Path | None:
    """The ASCII list saved with a binary spectrum: same folder, same name and the same impedance.

    The values are compared because a name does not settle it: in bdc_000426, ``cell6_wk24_soc100.csv`` holds the
    spectrum of another cell than ``cell6_wk24_soc100.ism``. A list has five significant digits.
    """
    for suffix in (".txt", ".csv"):
        twin = path.with_suffix(suffix)
        if not twin.is_file() or not ZahnerAdapter().sniff(twin, sample_text(twin, limit=8192)).confidence:
            continue
        columns = ("Frequency_Hz", "Zre_exp_Ohm", "Zim_exp_Ohm")
        try:
            spectra = [read_eis(source).select(columns).rows() for source in (path, twin)]
        except BatteryDataStewardError:
            continue
        if len(spectra[0]) == len(spectra[1]) and all(
            math.isclose(f, g, rel_tol=1e-3) and math.hypot(a - c, b - d) <= 1e-3 * math.hypot(a, b)
            for (f, a, b), (g, c, d) in zip(*spectra, strict=True)
        ):
            return twin
    return None
