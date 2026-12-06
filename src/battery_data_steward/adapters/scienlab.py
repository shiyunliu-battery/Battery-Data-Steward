"""Keysight Scienlab delimited measurement reports."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import polars as pl

from ..exceptions import UnsupportedFormatError
from ..io import read_table_with_metadata
from ..profiles import profile_column_map
from ..reports import DetectionResult
from .base import AdapterResult
from .generic import GenericAdapter

_REQUIRED = {"time", "teststep", "u[v]", "i[a]"}
_ACCUMULATORS = {"qpos[as]", "qneg[as]", "epos[j]", "eneg[j]"}


def _header_key(text: str) -> str:
    return re.sub(r"\s+", "", text.strip().strip('"').lower())


def _report_header(columns: dict[str, str]) -> bool:
    return columns.keys() >= _REQUIRED and bool(_ACCUMULATORS & columns.keys())


class ScienlabAdapter(GenericAdapter):
    id = "scienlab"
    display_name = "Keysight Scienlab"
    support_tier = "fixture-backed"
    evidence_tier = "public-fixture-backed"
    extensions = (".csv", ".txt", ".tsv")
    raw_current_sign = "charge-positive"
    column_aliases = {
        "voltage_v": ("U[V]", "U [V]"),
        "current_a": ("I[A]", "I [A]"),
        "power_w": ("P[W]", "P [W]"),
        "ambient_temperature_deg_c": ("T_Clima[°C]", "T_Clima [°C]"),
    }

    def sniff(self, path: Path, sample: str) -> DetectionResult:
        if path.suffix.lower() in self.extensions:
            for line in sample.splitlines()[:30]:
                columns = {_header_key(value): value for value in re.split(r"[;\t,]", line)}
                if _report_header(columns):
                    return DetectionResult(
                        self.id, 0.95, "Scienlab report clock, programme and accumulator columns"
                    )
        return DetectionResult(self.id, 0.0, "Scienlab report header not found")

    def read_raw_with_metadata(self, path: Path, options: dict[str, Any] | None = None) -> AdapterResult:
        table = read_table_with_metadata(path, options=options)
        columns = {_header_key(name): name for name in table.data.columns}
        if not _report_header(columns):
            raise UnsupportedFormatError(
                "Expected a Scienlab report with Time, Test step, U[V], I[A] and accumulators."
            )
        clock, programme = columns["time"], columns["teststep"]
        parameters = [name for name in table.data.columns if _header_key(name).startswith("ind_")]
        measured = [name for name in table.data.columns if name not in {clock, programme, *parameters}]
        parsed = table.data.with_row_index("__bds_source_data_row", offset=1)
        is_event = pl.col(clock).is_not_null() & pl.all_horizontal(pl.col(measured).is_null())
        markers = []
        updates = []
        clock_only = []
        for row in (
            parsed.filter(is_event)
            .select("__bds_source_data_row", clock, programme, *parameters)
            .iter_rows(named=True)
        ):
            locator = {"source_data_row": row["__bds_source_data_row"], "time": row[clock]}
            label = row[programme]
            if label and str(label).strip():
                markers.append({**locator, "label": label})
            values = {name: row[name] for name in parameters if row[name] is not None}
            if values:
                updates.append({**locator, "values": values})
            if not (label or values):
                clock_only.append(locator)
        metadata = dict(table.metadata)
        metadata["source_context"] = {
            "programme_markers": markers,
            "parameter_updates": updates,
            "clock_only_rows": clock_only,
            "row_locator": "one-based parsed data row after the header, including programme and parameter events",
            "source_file": path.name,
            "wall_time_timezone": "not declared by the report",
        }
        warnings = []
        if clock_only:
            warnings.append(
                f"Preserved {len(clock_only)} Scienlab timestamp-only record(s) in source context. "
                "The source row has no measurement or programme value."
            )
        return AdapterResult(table.data.filter(~is_event), warnings=warnings, metadata=metadata)

    def normalize(
        self,
        raw: pl.DataFrame,
        *,
        profile: dict[str, Any] | None = None,
        strict: bool = True,
        keep_raw: bool = False,
        current_sign: str = "charge-positive",
        repair_policy: str = "warn",
    ) -> AdapterResult:
        mapping = profile_column_map(profile or {})
        clock = next(name for name in raw.columns if _header_key(name) == "time")
        if not mapping.get("date_time") and clock not in mapping.get("test_time_s", ()):
            mapping["date_time"] = [clock]
        return super().normalize(
            raw,
            profile={**(profile or {}), "columns": mapping},
            strict=strict,
            keep_raw=keep_raw,
            current_sign=current_sign,
            repair_policy=repair_policy,
        )
