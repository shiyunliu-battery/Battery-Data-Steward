"""Gamry Framework native curves: power charge and discharge, and open-circuit potential (CORPOT).

Im is the cell current in the anodic convention (oxidation at the working electrode is positive), so it is charge
positive with the working electrode on the positive terminal. A CORPOT curve records the potential of the cell at
open circuit and has no current column. The ``Over`` column flags overloads per record; position 11 concerns the
auxiliary input only. Checked against the
Reference 3000 exports in Battery Data Commons (bdc_000402).
"""

from pathlib import Path
from typing import Any

import polars as pl

from ..exceptions import UnsupportedFormatError
from ..io import gamry_curve_tag
from ..reports import ColumnProvenance, DetectionResult
from .base import AdapterResult
from .generic import GenericAdapter


class GamryAdapter(GenericAdapter):
    id = "gamry"
    display_name = "Gamry Framework curves"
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
        tag = gamry_curve_tag(sample) if path.suffix.lower() == ".dta" else None
        if tag is None and path.suffix.lower() == ".dta" and sample.startswith("EXPLAIN\nTAG\t"):
            return DetectionResult(self.id, 0.98, "Gamry Framework impedance (ZCURVE) experiment tag")
        if tag is None:
            return DetectionResult(self.id, 0.0, "no Gamry Framework experiment tag")
        return DetectionResult(self.id, 0.98, f"Gamry Framework {tag} experiment tag")

    def read_raw_with_metadata(self, path: Path, options: dict[str, Any] | None = None) -> AdapterResult:
        result = super().read_raw_with_metadata(path, options)
        if "gamry_experiment" not in result.metadata:
            raise UnsupportedFormatError(f"Expected a native Gamry Framework curve file: {path}.")
        overloads = result.metadata.get("gamry_overloads", {}).get("cell_records")
        if overloads:
            result.warnings.append(
                f"Gamry: {overloads} record(s) carry overload flags other than the auxiliary input's in the Over "
                "column; see metadata['gamry_overloads']."
            )
        return result

    def normalize(self, raw: pl.DataFrame, **kwargs: Any) -> AdapterResult:
        if "Im" in raw.columns or raw["Gamry experiment"][0] != "CORPOT":
            return super().normalize(raw, **kwargs)
        result = super().normalize(raw.with_columns(pl.lit(0.0).alias("Im")), **kwargs)
        result.provenance = [
            ColumnProvenance(
                "current_a", "TAG CORPOT", transform="open-circuit potential curve: no current flows"
            )
            if item.column == "current_a" and item.source == "Im"
            else item
            for item in result.provenance
        ]
        result.metadata["mapped_columns"] = [
            c for c in result.metadata.get("mapped_columns", []) if c != "Im"
        ]
        return result
