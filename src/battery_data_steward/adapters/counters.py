"""Shared handling of cycler throughput counters."""

from __future__ import annotations

import polars as pl

from ..reports import ColumnProvenance
from .base import AdapterResult

DISCHARGE_COUNTERS = ("discharge_capacity_ah", "discharge_energy_wh")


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
