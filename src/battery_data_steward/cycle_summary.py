"""Read reported cycle totals from an Excel worksheet with row-level provenance."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path

import polars as pl

from .adapters.neware import _read_excel_sheet_as_pandas
from .exceptions import UnsupportedFormatError
from .io import xlsx_sheet_names

_CAPACITY_FIELDS = ("charge_capacity_ah", "discharge_capacity_ah")
_NATIVE_CAPACITY = {
    "charge_capacity_ah": re.compile(r"(?:chg|charge)\.?\s*capacity\s*\((m?Ah)\)", re.I),
    "discharge_capacity_ah": re.compile(r"(?:dchg|discharge)\.?\s*capacity\s*\((m?Ah)\)", re.I),
}
_NATIVE_COLUMNS = {
    "cycle_index": ("Cycle Index", "Cycle ID", "Cycle"),
    "source_start": ("Absolute start time",),
    "source_end": ("Absolute end time",),
}


def read_cycle_summary(
    path: str | Path,
    *,
    sheet: str | None = None,
    columns: Mapping[str, str] | None = None,
    capacity_unit: str | None = None,
) -> pl.DataFrame | None:
    """Read a native Neware Cycle sheet, or an explicitly mapped author worksheet.

    The rows are reported observations and do not have a time-series clock.
    A native layout may occur in a workbook with or without Record/Step sheets.
    Without an explicit mapping, an unrelated or unrecognized workbook returns None.
    With a mapping, supply the worksheet name and the declared unit (Ah or mAh).
    Duplicate cycle IDs are retained with distinct one-based worksheet rows.
    """
    import pandas as pd

    source = Path(path)
    if columns is not None:
        allowed = {"cycle_index", "source_start", "source_end", *_CAPACITY_FIELDS}
        if (
            sheet is None
            or capacity_unit not in {"Ah", "mAh"}
            or not set(columns) <= allowed
            or "cycle_index" not in columns
            or not set(columns).intersection(_CAPACITY_FIELDS)
            or len(set(columns.values())) != len(columns)
        ):
            raise ValueError(
                "Map cycle_index and at least one capacity column, with sheet and capacity_unit."
            )
    elif sheet is not None or capacity_unit is not None:
        raise ValueError("sheet and capacity_unit require an explicit column mapping.")

    match source.suffix.lower():
        case ".xlsx":
            names = xlsx_sheet_names(source)
        case ".xls":
            with pd.ExcelFile(source) as workbook:
                names = workbook.sheet_names
        case _:
            if columns is not None:
                raise UnsupportedFormatError("Cycle summaries require an Excel workbook.")
            return None
    selected = (
        sheet
        if columns is not None
        else next((name for name in names if name.strip().casefold() == "cycle"), None)
    )
    if selected is None:
        return None
    if selected not in names:
        raise ValueError(f"{source}: no worksheet named {selected!r}.")

    raw = _read_excel_sheet_as_pandas(source, selected, pd, worksheet_rows=True)
    headers = list(raw.columns)
    if columns is None:
        mapped = {
            field: next((header for header in aliases if header in headers), None)
            for field, aliases in _NATIVE_COLUMNS.items()
        }
        units = {}
        for field, pattern in _NATIVE_CAPACITY.items():
            matches = [(name, found[1]) for name in headers if (found := pattern.fullmatch(name))]
            if len(matches) != 1:
                return None
            mapped[field], units[field] = matches[0]
        if mapped["cycle_index"] is None:
            return None
    else:
        if missing := set(columns.values()) - set(headers):
            raise ValueError(f"{source}:{selected}: missing mapped columns {sorted(missing)}.")
        mapped = dict(columns)
        units = dict.fromkeys(_CAPACITY_FIELDS, capacity_unit)

    data = pl.DataFrame(
        {
            field: [None if pd.isna(value) else value for value in raw[name]]
            for field, name in mapped.items()
            if name is not None
        },
        strict=False,
        infer_schema_length=None,
    )
    data = data.with_columns(
        pl.Series("source_row", list(raw.index), dtype=pl.Int64),
        pl.lit(source.name).alias("source_file"),
        pl.lit(selected).alias("source_sheet"),
        pl.lit("neware" if columns is None else "author").alias("source_kind"),
    )
    cycle = pl.col("cycle_index").cast(pl.Float64, strict=False)
    if (
        data.is_empty()
        or data.select((~(cycle.is_finite() & (cycle == cycle.floor()))).fill_null(True).any()).item()
    ):
        raise ValueError(f"{source}:{selected}: expected an integer cycle ID in each summary row.")
    data = data.with_columns(cycle.cast(pl.Int64))

    for field in _CAPACITY_FIELDS:
        value = (
            pl.col(field).cast(pl.Float64, strict=False)
            if field in data.columns
            else pl.lit(None, pl.Float64)
        )
        invalid = value.is_not_null() & (~value.is_finite() | (value < 0))
        if field in data.columns:
            original = pl.col(field)
            invalid |= (
                original.is_not_null() & (original.cast(pl.String).str.strip_chars() != "") & value.is_null()
            )
        if data.select(invalid.any()).item():
            raise ValueError(f"{source}:{selected}: invalid non-negative capacity in {mapped.get(field)!r}.")
        factor = 0.001 if str(units.get(field)).casefold() == "mah" else 1.0
        data = data.with_columns(
            (value * factor).alias(field),
            pl.lit(mapped.get(field), dtype=pl.String).alias(f"{field.removesuffix('_ah')}_column"),
            pl.lit(units.get(field) if mapped.get(field) else None, dtype=pl.String).alias(
                f"{field.removesuffix('_ah')}_source_unit"
            ),
        )

    return data.with_columns(
        (pl.col(field).cast(pl.String) if field in data.columns else pl.lit(None, pl.String)).alias(field)
        for field in ("source_start", "source_end")
    )
