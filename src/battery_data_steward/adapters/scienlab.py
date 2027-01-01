"""Keysight Scienlab measurement reports: delimited text, and MDF 4 written by Energy Storage Discover (ESD)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import polars as pl

from ..exceptions import UnsupportedFormatError
from ..io import read_table_with_metadata
from ..mdf import ESD_PROGRAM
from ..profiles import profile_column_map
from ..reports import DetectionResult
from .base import AdapterResult
from .counters import add_counter, counter_values, discharge_counters_as_magnitudes
from .generic import GenericAdapter

_REQUIRED = {"time", "teststep", "u[v]", "i[a]"}
_MDF_CHANNELS = {"voltage_v": "U", "current_a": "I", "ambient_temperature_deg_c": "ClimaTemp"}
_ACCUMULATORS = {"qpos[as]", "qneg[as]", "epos[j]", "eneg[j]"}
_CHARGE_COUNTERS = {"qpos[as]": "charge_capacity_ah", "qneg[as]": "discharge_capacity_ah"}


def _header_key(text: str) -> str:
    return re.sub(r"\s+", "", text.strip().strip('"').lower())


def _report_header(columns: dict[str, str]) -> bool:
    return columns.keys() >= _REQUIRED and bool(_ACCUMULATORS & columns.keys())


def _clock_only(rows: list[dict[str, Any]]) -> list[str]:
    if not rows:
        return []
    return [
        f"Preserved {len(rows)} Scienlab timestamp-only record(s) in source context. "
        "The source row has no measurement or programme value."
    ]


class ScienlabAdapter(GenericAdapter):
    id = "scienlab"
    display_name = "Keysight Scienlab"
    support_tier = "fixture-backed"
    evidence_tier = "public-fixture-backed"
    extensions = (".csv", ".txt", ".tsv", ".mf4")
    raw_current_sign = "charge-positive"
    column_aliases = {
        "voltage_v": ("U[V]", "U [V]"),
        "current_a": ("I[A]", "I [A]"),
        "power_w": ("P[W]", "P [W]"),
        "ambient_temperature_deg_c": ("T_Clima[°C]", "T_Clima [°C]", "Ambient Temperature [°C]"),
    }

    def sniff(self, path: Path, sample: str) -> DetectionResult:
        if path.suffix.lower() == ".mf4":
            if sample.startswith("ASAM MDF 4.") and sample.endswith(f" {ESD_PROGRAM}"):
                return DetectionResult(self.id, 0.98, sample)
        elif path.suffix.lower() in self.extensions:
            for line in sample.splitlines()[:30]:
                columns = {_header_key(value): value for value in re.split(r"[;\t,]", line)}
                if _report_header(columns):
                    return DetectionResult(
                        self.id, 0.95, "Scienlab report clock, programme and accumulator columns"
                    )
        return DetectionResult(self.id, 0.0, "Scienlab report header not found")

    def read_raw_with_metadata(self, path: Path, options: dict[str, Any] | None = None) -> AdapterResult:
        if path.suffix.lower() == ".mf4":
            return self._read_mdf(path, options or {})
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
        return AdapterResult(
            table.data.filter(~is_event), warnings=_clock_only(clock_only), metadata=metadata
        )

    def _read_mdf(self, path: Path, options: dict[str, Any]) -> AdapterResult:
        channels = options.get("mdf_channels") or _MDF_CHANNELS
        table = read_table_with_metadata(path, options={**options, "mdf_channels": channels})
        # The tester flags both signals as invalid in a record that holds only a time.
        empty = pl.col("Voltage [V]").is_null() & pl.col("Current [A]").is_null()
        rows = [{"time_s": time} for time in table.data.filter(empty)["Test Time [s]"].to_list()]
        table.metadata["source_context"]["clock_only_rows"] = rows
        return AdapterResult(table.data.filter(~empty), warnings=_clock_only(rows), metadata=table.metadata)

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
        clock = next((name for name in raw.columns if _header_key(name) == "time"), None)
        if clock and not mapping.get("date_time") and clock not in mapping.get("test_time_s", ()):
            mapping["date_time"] = [clock]
        result = super().normalize(
            raw,
            profile={**(profile or {}), "columns": mapping},
            strict=strict,
            keep_raw=keep_raw,
            current_sign=current_sign,
            repair_policy=repair_policy,
        )
        if (profile or {}).get("raw_current_sign") in {None, self.raw_current_sign}:
            self._add_charge_counters(result, raw, (profile or {}).get("decimal_separator"))
        return result

    @staticmethod
    def _add_charge_counters(result: AdapterResult, raw: pl.DataFrame, decimal: str | None) -> None:
        """``Qpos`` and ``Qneg`` are running totals that go on from one test to the next. The energy counters beside
        them stay unmapped: in a report of bdc_000303 they stand still while the charge counters run."""
        for key, label in _CHARGE_COUNTERS.items():
            source = next((name for name in raw.columns if _header_key(name) == key), None)
            if source is None or source not in result.metadata["unmapped_columns"]:
                continue
            if label in result.data.columns:
                continue
            values = counter_values(raw, source, decimal) / 3600
            add_counter(result, raw, source, label, values=values, transform="running total, A s / 3600")
        discharge_counters_as_magnitudes(result)
