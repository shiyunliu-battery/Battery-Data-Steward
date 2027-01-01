"""BaSyTec cycler adapter.

``Ah[Ah]`` and ``Wh[Wh]`` are net counters: they rise in charge and fall in discharge over the whole test, so they
are neither a charge nor a discharge capacity. ``Ah-Step`` and ``Wh-Step`` count the same way and restart at every
step; ``Ah-Charge`` and ``Ah-Discharge`` are the running totals of each direction. Checked against the text exports in
Battery Data Commons bdc_000015 and bdc_000398.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl

from ..io import read_table_with_metadata, read_text
from .base import AdapterResult
from .counters import add_counter, counter_values
from .generic import GenericAdapter


class BasytecAdapter(GenericAdapter):
    id = "basytec"
    display_name = "BaSyTec"
    adapter_version = "1"
    support_tier = "fixture-backed"
    evidence_tier = "public-fixture-backed"
    raw_current_sign = "charge-positive"
    signatures = ("basytec", "run_time", "c_vol", "c_cur", "~time[h]", "u[v]", "i[a]")
    column_aliases = {
        "test_time_s": ("run_time", "time", "~Time[h]", "Time[h]", "Time[s]"),
        "step_time_s": ("t-Step[h]", "t-Set[h]"),
        "voltage_v": ("c_vol", "voltage", "U[V]", "U_Battery"),
        "current_a": ("c_cur", "current", "I[A]", "I_Battery"),
        "cycle_index": ("Cyc-Count", "Cycle", "CycCount"),
        "step_index": ("Line", "Step", "Command"),
        "ambient_temperature_deg_c": (
            "c_temp",
            "c_surf_temp",
            "amb_temp",
            "temperature",
            "T1[°C]",
            "T1[癈]",
        ),
        "charge_capacity_ah": ("ah_ch", "Ah-Charge"),
        "discharge_capacity_ah": ("ah_dch", "Ah-Discharge"),
    }

    def read_raw_with_metadata(self, path: Path, options: dict[str, Any] | None = None) -> AdapterResult:
        result = read_table_with_metadata(path, options=options)
        metadata = dict(result.metadata)
        data = result.data

        try:
            text, _encoding = read_text(path)
        except OSError:
            text = ""
        start = _parse_basytec_start_time(text)
        if start is not None:
            metadata["basytec_start_of_test"] = start.isoformat()
            data = _add_datetime_column(data, start)

        return AdapterResult(data, metadata=metadata)

    def normalize(self, raw: pl.DataFrame, **kwargs: Any) -> AdapterResult:
        result = super().normalize(raw, **kwargs)
        profile = kwargs.get("profile") or {}
        decimal = profile.get("decimal_separator")
        unused = set(result.metadata["unmapped_columns"])
        for prefix, quantity in (("Ah", "capacity_ah"), ("Wh", "energy_wh")):
            net, step = f"{prefix}[{prefix}]", f"{prefix}-Step"
            if net in unused:
                add_counter(
                    result,
                    raw,
                    net,
                    f"source_{quantity}",
                    values=counter_values(raw, net, decimal),
                    transform="net counter of the test as recorded: it rises in charge and falls in discharge",
                )
            if (
                step not in unused
                or {f"charge_{quantity}", f"discharge_{quantity}"} & set(result.data.columns)
                or profile.get("raw_current_sign") not in {None, self.raw_current_sign}
            ):
                continue
            values = counter_values(raw, step, decimal)
            for direction, recorded in (("charge", values >= 0), ("discharge", values <= 0)):
                add_counter(
                    result,
                    raw,
                    step,
                    f"{direction}_{quantity}",
                    values=values.to_frame().select(pl.when(recorded).then(pl.first().abs())).to_series(),
                    transform=f"step counter in {direction} (step-reset accumulator, negative in discharge)",
                )
            result.metadata["accumulator_reset_scope"] = "step"
        return result


def _parse_basytec_start_time(text: str) -> datetime | None:
    for line in text.splitlines()[:80]:
        if "start of test" not in line.lower():
            continue
        _label, _sep, value = line.partition(":")
        value = value.strip()
        for fmt in ("%d.%m.%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%m/%d/%Y %H:%M:%S"):
            try:
                return datetime.strptime(value, fmt)
            except ValueError:
                continue
    return None


def _add_datetime_column(data: pl.DataFrame, start: datetime) -> pl.DataFrame:
    if data.is_empty() or "DateTime" in data.columns:
        return data
    source = next(
        (column for column in ("~Time[h]", "Time[h]", "Time[s]", "run_time") if column in data.columns), None
    )
    if source is None:
        return data
    factor = 3600.0 if "[h]" in source.lower() else 1.0
    offsets = data[source].cast(pl.Float64, strict=False).to_list()
    values = [
        None if value is None else (start + timedelta(seconds=float(value) * factor)).isoformat()
        for value in offsets
    ]
    return data.with_columns(pl.Series("DateTime", values))
