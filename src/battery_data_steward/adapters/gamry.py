"""Gamry Framework native power charge and discharge curves."""

from pathlib import Path
from typing import Any

from ..exceptions import UnsupportedFormatError
from ..io import gamry_power_tag
from ..reports import DetectionResult
from .base import AdapterResult
from .generic import GenericAdapter


class GamryAdapter(GenericAdapter):
    id = "gamry"
    display_name = "Gamry Framework power curves"
    extensions = (".dta",)
    raw_current_sign = "charge-positive"
    column_aliases = {
        "record_index": ("Pt",),
        "test_time_s": ("T",),
        "voltage_v": ("Vf",),
        "current_a": ("Im",),
        "power_w": ("Pwr",),
    }

    def sniff(self, path: Path, sample: str) -> DetectionResult:
        tag = gamry_power_tag(sample) if path.suffix.lower() == ".dta" else None
        if tag is None:
            return DetectionResult(self.id, 0.0, "no Gamry Framework power-curve tag")
        return DetectionResult(self.id, 0.98, f"Gamry Framework {tag} experiment tag")

    def read_raw_with_metadata(self, path: Path, options: dict[str, Any] | None = None) -> AdapterResult:
        result = super().read_raw_with_metadata(path, options)
        if "gamry_experiment" not in result.metadata:
            raise UnsupportedFormatError(f"Expected a native Gamry Framework power-curve file: {path}.")
        return result
