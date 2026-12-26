"""Chroma Battery Pro CSV reports (17011, 17020 and related regenerative cyclers).

Three ``key : value`` lines (Recipe Name, Lot No., Serial No.) and a blank line precede the column row. ``Current(A)``
is a magnitude; ``Power(W)`` is signed, positive in charge. ``Capacity(Ah)`` and ``Energy(KWh)`` are magnitudes that
restart at each step. ``Test Time`` is the wall clock and ``Test Time(ms)`` the elapsed test time, which does not
advance during pauses. ``Step`` counts every step run and ``Loop`` the repetitions; ``Status`` states on the last
record of a step why it ended. Checked against the 17020 exports and their data dictionary in Battery Data Commons
(bdc_000441).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import polars as pl

from ..exceptions import UnsupportedFormatError
from ..io import read_table_with_metadata
from ..reports import ColumnProvenance, DetectionResult
from .base import AdapterResult
from .generic import GenericAdapter
from .preamble import read_preamble

_REQUIRED = {"Step Mode", "Voltage(V)", "Current(A)", "Power(W)", "Test Time(ms)"}
_COUNTERS = {
    "Capacity(Ah)": ("charge_capacity_ah", "discharge_capacity_ah", 1.0),
    "Energy(KWh)": ("charge_energy_wh", "discharge_energy_wh", 1000.0),
}
_POWER_NOISE_W = 1e-3
# Status codes that end a step, by their beginning. "Func" is a condition of the recipe the file does not name.
_STEP_ENDS = {
    "StepFinishByCut_Time": "time",
    "StepFinishByCut_V": "voltage",
    "StepFinishByCut_I": "current",
    "StepFinishByCut_Q": "capacity",
    "StepFinishByCut_Func": "function",
    "Program_Abort": "aborted",
    "Error_": "error",
}


def _step_end(status: str | None) -> str | None:
    return next((end for code, end in _STEP_ENDS.items() if (status or "").startswith(code)), None)


def _directions(raw: pl.DataFrame) -> tuple[list[str | None], int]:
    """Direction of each record from its Step Mode, or from the sign of Power(W) for modes without one.

    Also returns the number of records whose Step Mode direction contradicts the sign of Power(W).
    """
    directions: list[str | None] = []
    contrary = 0
    for mode, power in zip(
        raw["Step Mode"].cast(pl.Utf8).to_list(),
        raw["Power(W)"].cast(pl.Float64, strict=False).to_list(),
        strict=True,
    ):
        text = (mode or "").lower()
        by_power = (
            None
            if power is None or abs(power) <= _POWER_NOISE_W
            else ("charge" if power > 0 else "discharge")
        )
        by_mode = (
            "rest"
            if text == "rest"
            else "discharge"
            if "discharge" in text
            else "charge"
            if "charge" in text
            else None
        )
        if by_mode in {"charge", "discharge"} and by_power not in {None, by_mode}:
            contrary += 1
        directions.append(by_mode or by_power)
    return directions, contrary


class ChromaAdapter(GenericAdapter):
    id = "chroma"
    display_name = "Chroma Battery Pro"
    support_tier = "fixture-backed"
    evidence_tier = "public-fixture-backed"
    extensions = (".csv",)
    raw_current_sign = "charge-positive"
    column_aliases = {
        "test_time_s": ("Test Time(ms)",),
        "date_time": ("Test Time",),
        "voltage_v": ("Voltage(V)",),
        "current_a": ("Current(A)",),
        "power_w": ("Power(W)",),
        "cycle_index": ("Cycle",),
        "step_index": ("Step",),
        "loop_index": ("Loop",),
        "step_label": ("Step Mode",),
    }

    def sniff(self, path: Path, sample: str) -> DetectionResult:
        lines = sample.lstrip("\ufeff").splitlines()[:10]
        recipe = path.suffix.lower() in self.extensions and bool(lines) and lines[0].startswith("Recipe Name")
        if recipe and any({cell.strip() for cell in line.split(",")} >= _REQUIRED for line in lines):
            return DetectionResult(self.id, 0.95, "Battery Pro recipe header and column row")
        return DetectionResult(self.id, 0.0, "Battery Pro report header not found")

    def read_raw_with_metadata(self, path: Path, options: dict[str, Any] | None = None) -> AdapterResult:
        table = read_table_with_metadata(path, options=options)
        if not set(table.data.columns) >= _REQUIRED:
            raise UnsupportedFormatError(f"{path.name}: expected Battery Pro columns {sorted(_REQUIRED)}.")
        metadata = dict(table.metadata)
        metadata["source_context"] = {
            "information": read_preamble(
                path, table.metadata["header_row"], encoding=table.metadata["encoding"], separator=":"
            ),
            "source_file": path.name,
            "layout": "Battery Pro CSV: recipe, lot and serial lines, blank line, column row, records",
        }
        metadata["raw_current_sign"] = self.raw_current_sign
        metadata["current_sign_basis"] = (
            "Battery Pro: Current(A) is a magnitude, signed by Step Mode or Power(W)"
        )
        return AdapterResult(table.data, metadata=metadata)

    def normalize(self, raw: pl.DataFrame, **kwargs: Any) -> AdapterResult:
        directions, contrary = _directions(raw)
        sign = pl.Series([{"charge": 1.0, "discharge": -1.0, "rest": 1.0}.get(d) for d in directions])
        magnitude = raw["Current(A)"].cast(pl.Float64, strict=False)
        signed = pl.when(magnitude == 0).then(0.0).otherwise(magnitude * sign).alias("Current(A)")
        counters = [name for name in _COUNTERS if name in raw.columns]
        result = super().normalize(raw.with_columns(signed).drop(counters), **kwargs)
        for item in result.provenance:
            if item.column == "current_a" and item.source == "Current(A)":
                item.transform = "magnitude signed by the direction in Step Mode or Power(W)"
        unsigned = sum(
            d is None and m not in (None, 0.0) for d, m in zip(directions, magnitude.to_list(), strict=True)
        )
        result.metadata["chroma"] = {"direction_contrary_rows": contrary, "direction_unknown_rows": unsigned}
        if contrary:
            result.warnings.append(
                f"Battery Pro: {contrary} record(s) have a Step Mode direction opposite to the sign of Power(W)."
            )
        if unsigned:
            result.warnings.append(
                f"Battery Pro: {unsigned} nonzero current record(s) have no direction in Step Mode or Power(W); "
                "their current was left empty."
            )
        for source in counters:
            charge, discharge, factor = _COUNTERS[source]
            values = (raw[source].cast(pl.Float64, strict=False) * factor).to_list()
            for label, direction in ((charge, "charge"), (discharge, "discharge")):
                column = [
                    v if d == direction or v == 0 else None for v, d in zip(values, directions, strict=True)
                ]
                result.data = result.data.with_columns(pl.Series(label, column, dtype=pl.Float64))
                result.provenance.append(
                    ColumnProvenance(
                        label,
                        f"{source}|Step Mode|Power(W)",
                        source_unit=source[source.index("(") + 1 : -1],
                        transform=f"step counter in {direction} records (step-reset accumulator)",
                    )
                )
        if "Status" in raw.columns:
            ends = [_step_end(status) for status in raw["Status"].cast(pl.Utf8).to_list()]
            result.data = result.data.with_columns(pl.Series("step_end", ends, dtype=pl.Utf8))
            result.provenance.append(
                ColumnProvenance("step_end", "Status", transform="end reason named from the status code")
            )
        if counters:
            result.metadata["accumulator_reset_scope"] = "step"
            result.metadata["mapped_columns"] = sorted(
                {*result.metadata.get("mapped_columns", []), *counters}
            )
        return result
