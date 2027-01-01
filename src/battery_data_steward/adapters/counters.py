"""Shared handling of cycler throughput counters."""

from __future__ import annotations

import polars as pl

from ..reports import ColumnProvenance
from .base import AdapterResult
from .normalization import _convert_column

DISCHARGE_COUNTERS = ("discharge_capacity_ah", "discharge_energy_wh")


def add_counter(
    result: AdapterResult,
    raw: pl.DataFrame,
    source: str,
    label: str,
    *,
    transform: str,
    values: pl.Series | None = None,
) -> None:
    """Add a counter of the tester, by default as recorded, and list its source column as read."""
    if values is None:
        values = counter_values(raw, source)
    result.data = result.data.with_columns(values.alias(label))
    result.provenance.append(ColumnProvenance(label, source, transform=transform))
    result.metadata["mapped_columns"] = sorted({*result.metadata.get("mapped_columns", []), source})
    result.metadata["unmapped_columns"] = [
        column for column in result.metadata.get("unmapped_columns", []) if column != source
    ]
    if f"raw:{source}" in result.data.columns:
        result.data = result.data.drop(f"raw:{source}")


def counter_values(raw: pl.DataFrame, source: str, decimal_separator: str | None = None) -> pl.Series:
    return _convert_column(raw[source], source, "charge_capacity_ah", decimal_separator=decimal_separator)[0]


def discharge_counters_as_magnitudes(result: AdapterResult) -> None:
    """Report discharge counters that the source records as non-positive numbers as magnitudes."""
    for label in DISCHARGE_COUNTERS:
        if label not in result.data.columns:
            continue
        values = result.data[label]
        if (values > 0).any() or not (values < 0).any():
            continue
        source = next(item.source for item in result.provenance if item.column == label)
        result.data = result.data.with_columns(pl.col(label).abs())
        result.provenance.append(
            ColumnProvenance(
                label, source, transform="magnitude of a discharge counter the source records as negative"
            )
        )
