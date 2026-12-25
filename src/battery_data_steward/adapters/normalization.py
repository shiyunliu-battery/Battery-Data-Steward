"""Shared normalization logic used by native adapters."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import UTC, timedelta
from itertools import pairwise
from typing import Any

import pandas as pd
import polars as pl

from ..exceptions import ConversionError
from ..io import looks_like_bitrode_csv
from ..profiles import profile_column_map
from ..reports import ColumnProvenance, ValidationIssue
from ..schema import (
    ALL_COLUMNS,
    CANONICAL_COLUMNS,
    LABEL_TO_SPEC,
    REQUIRED_COLUMNS,
    aliases_for,
    canonical_label_for,
    symbol_label,
    symbol_unit,
)

VALID_CURRENT_SIGN = {"preserve", "discharge-positive", "charge-positive"}
VALID_REPAIR_POLICY = {"none", "warn", "repair"}


@dataclass
class NormalizationState:
    warnings: list[str]
    provenance: list[ColumnProvenance]
    used_columns: set[str]
    # structured findings about how the file was read; read_with_report adds them to the validation issues
    issues: list[ValidationIssue] = field(default_factory=list)
    current_sign: dict[str, Any] = field(default_factory=dict)


def normalize_raw_frame(
    raw: pl.DataFrame,
    *,
    adapter_id: str,
    aliases: dict[str, tuple[str, ...]] | None = None,
    profile: dict[str, Any] | None = None,
    strict: bool = True,
    keep_raw: bool = False,
    current_sign: str = "charge-positive",
    raw_current_sign: str = "unknown",
):
    from .base import AdapterResult

    if current_sign not in VALID_CURRENT_SIGN:
        raise ConversionError(
            f"current_sign must be one of {sorted(VALID_CURRENT_SIGN)}, got {current_sign!r}"
        )

    decimal_separator = (profile or {}).get("decimal_separator")
    if decimal_separator not in {None, ".", ","}:
        raise ConversionError("decimal_separator must be '.' or ','.")
    declared_current_sign = (profile or {}).get("raw_current_sign")
    if declared_current_sign is not None and declared_current_sign not in (
        "charge-positive",
        "discharge-positive",
    ):
        raise ConversionError("Profile raw_current_sign must be 'charge-positive' or 'discharge-positive'.")
    raw = _clean_raw_columns(raw)
    aliases = _canonicalize_alias_map(aliases or {})
    if looks_like_bitrode_csv(raw.columns):
        for label, source in (("voltage_v", "Instantaneous Volts"), ("current_a", "Instantaneous Amps")):
            aliases[label] = (source, *aliases.get(label, ()))
    profile_map = profile_column_map(profile or {})
    wall_source = _wall_clock_source(raw, profile_map)
    if wall_source is not None:
        aliases["date_time"] = (wall_source, *aliases.get("date_time", ()))
    state = NormalizationState(warnings=[], provenance=[], used_columns=set())
    output: dict[str, pl.Series] = {}
    date_order, date_order_record = _resolve_date_order(
        raw, profile or {}, profile_map, aliases, state, decimal_separator=decimal_separator
    )

    for spec in CANONICAL_COLUMNS:
        label = spec.label
        candidates = tuple(profile_map.get(label, ())) + tuple(aliases.get(label, ())) + aliases_for(label)
        available = raw.columns
        if label == "test_time_s" and wall_source is not None:
            available = [column for column in available if column != wall_source]
        source = _find_column(available, candidates)
        if source is None and spec.unit == "degC":
            source = _find_kelvin_column(raw.columns, candidates, state.used_columns)
        if source is None:
            source = _find_symbol_column(available, label, state.used_columns)
        embedded_unit = None
        if source is None and label in {"voltage_v", "current_a"}:
            actual = find_embedded_actual_measurement(raw, label)
            if actual is not None:
                source, embedded_unit = actual
        if source is None:
            continue
        series, source_unit, transform = _convert_column(
            raw[source],
            source,
            label,
            date_order=date_order,
            decimal_separator=decimal_separator,
            embedded_unit=embedded_unit,
        )
        if source_unit is None and symbol_label(source) == label:
            source_unit = symbol_unit(source)  # t_s, I_exp_A: the unit after the last underscore
        output[label] = series.alias(label)
        state.used_columns.add(source)
        state.provenance.append(ColumnProvenance(label, source, source_unit=source_unit, transform=transform))
        if (
            spec.unit == "degC"
            and source_unit
            and not source_unit.isdigit()
            and _celsius_offset(source_unit) is None
        ):
            state.warnings.append(
                f"Temperature column {source!r} states the unit {source_unit!r}, which is neither Celsius nor kelvin; "
                "its values are kept as recorded. Verify the unit before using the temperature."
            )

    _map_temperature_roles(raw, output, state, decimal_separator=decimal_separator)
    if "cycle_index" not in profile_map:  # a column the profile names was chosen by a person
        _check_cycle_columns(raw, state, decimal_separator=decimal_separator)
    _split_undirected_accumulators(
        output, raw, state, status_aliases=aliases.get("status", ()), decimal_separator=decimal_separator
    )
    _derive_datetime_columns(output, raw, state, date_order=date_order)
    _derive_test_time(output, state)
    raw_current = output.get("current_a")
    if raw_current is not None:
        state.current_sign.update(
            requested_sign=current_sign,
            effective_sign=None,
            evidence=None,
            status="preserved" if current_sign == "preserve" else "unverified",
        )
        if declared_current_sign is not None:
            # current_sign_basis names the evidence for the declared convention, such as the export documentation.
            source = (profile or {}).get("current_sign_basis") or "profile.raw_current_sign"
            _apply_raw_current_sign(output, state, current_sign, declared_current_sign, source=source)
        else:
            _apply_current_sign(output, raw, state, current_sign, raw_current_sign)
    if "power_w" in output and raw_current is not None and not raw_current.equals(output["current_a"]):
        state.warnings.append(
            "Source power was preserved after current-sign normalization; its sign convention is unknown. Verify power against voltage and current before energy analysis."
        )
    _derive_power(output, state)

    if keep_raw:
        for col in raw.columns:
            if col in state.used_columns:
                continue
            raw_name = f"raw:{col}"
            if raw_name not in output:
                output[raw_name] = raw[col].alias(raw_name)

    if strict:
        missing = [col for col in REQUIRED_COLUMNS if col not in output]
        if missing:
            raise ConversionError(
                f"Missing required canonical columns after {adapter_id} normalization: {missing}. "
                f"Raw columns: {raw.columns}"
            )

    ordered = [label for label in ALL_COLUMNS if label in output]
    ordered.extend(col for col in output if col not in ordered)
    df = pl.DataFrame([output[col] for col in ordered]) if output else pl.DataFrame()
    unmapped = [col for col in raw.columns if col not in state.used_columns]
    return AdapterResult(
        df,
        warnings=state.warnings,
        provenance=state.provenance,
        metadata={
            "mapped_columns": sorted(state.used_columns),
            "unmapped_columns": unmapped,
            "accumulator_reset_scope": (profile or {}).get("accumulator_reset_scope", "unknown"),
            "raw_current_sign": declared_current_sign or raw_current_sign,
            **({"current_sign_normalization": state.current_sign} if state.current_sign else {}),
            **({"date_order": date_order_record} if date_order_record else {}),
            "reading_issues": [issue.to_dict() for issue in state.issues],
        },
    )


def _split_undirected_accumulators(
    output: dict[str, pl.Series],
    raw: pl.DataFrame,
    state: NormalizationState,
    *,
    status_aliases: tuple[str, ...] = (),
    decimal_separator: str | None = None,
) -> None:
    status_source = _find_column(
        raw.columns, ("Status", "State", "Step Type", "Step State", "工步类型", "状态", *status_aliases)
    )
    statuses = (
        [_classify_status(value) for value in raw[status_source].to_list()]
        if status_source
        else [None] * raw.height
    )
    directions = {"charge", "discharge"}.intersection(statuses)
    for kind, candidates, unit in (
        (
            "capacity",
            (
                "Capacity(mAh)",
                "Capacity(Ah)",
                "Capacity",
                "容量(Ah)",
                "容量(mAh)",
                "Capacity/mA.h",
                "Amp-hr",
                "(Q-Qo)/mA.h",
            ),
            "ah",
        ),
        ("energy", ("Energy(Wh)", "Energy", "Watt-hr"), "wh"),
    ):
        source = _find_column(raw.columns, candidates)
        if source is None or source in state.used_columns:
            continue
        values, source_unit, transform = _convert_column(
            raw[source], source, f"charge_{kind}_{unit}", decimal_separator=decimal_separator
        )
        state.used_columns.add(source)
        output[f"source_{kind}_{unit}"] = values.alias(f"source_{kind}_{unit}")
        state.provenance.append(
            ColumnProvenance(f"source_{kind}_{unit}", source, source_unit=source_unit, transform=transform)
        )
        for direction in ("charge", "discharge"):
            label = f"{direction}_{kind}_{unit}"
            if label in output or not directions:
                continue
            recorded = direction in directions
            output[label] = pl.Series(
                label,
                [
                    abs(value)
                    if recorded and value is not None and (status == direction or value == 0)
                    else None
                    for value, status in zip(values.to_list(), statuses, strict=True)
                ],
                dtype=pl.Float64,
            )
            state.provenance.append(
                ColumnProvenance(
                    label,
                    f"{source}|{status_source}",
                    source_unit=source_unit,
                    transform=(
                        "split undirected accumulator by explicit status"
                        if recorded
                        else "no source records in this direction; all values missing"
                    ),
                )
            )
        if any(status not in {"charge", "discharge", "rest"} for status in statuses):
            state.warnings.append(
                f"{source} has rows without an explicit charge/discharge state; source values were retained without assigning a directional accumulator."
            )


def repair_bds_frame(df: pl.DataFrame, *, policy: str = "warn") -> tuple[pl.DataFrame, list[str]]:
    warnings: list[str] = []
    if policy not in VALID_REPAIR_POLICY:
        raise ConversionError(f"repair_policy must be one of {sorted(VALID_REPAIR_POLICY)}, got {policy!r}")
    if df.is_empty() or "test_time_s" not in df.columns:
        return df, warnings

    if policy == "none":
        return df, []
    if policy == "warn":
        return df, _repair_operations(df)

    original_times = [
        t for t in df["test_time_s"].cast(pl.Float64, strict=False).drop_nulls().to_list() if math.isfinite(t)
    ]
    if any(after < before for before, after in pairwise(original_times)):
        return df, ["Backward test times were retained in source order for validation."]

    before = df.height
    required_present = [c for c in REQUIRED_COLUMNS if c in df.columns]
    if required_present:
        mask = pl.any_horizontal([pl.col(c).is_null() for c in required_present])
        df = df.filter(~mask)
        dropped = before - df.height
        if dropped:
            warnings.append(f"Dropped {dropped} rows with null required values.")

    if df.is_empty():
        return df, warnings

    raw_times = df["test_time_s"].cast(pl.Float64, strict=False).to_list()
    if any(t is not None and not math.isfinite(float(t)) for t in raw_times):
        warnings.append("Non-finite test times were set to null before repair.")
        df = df.with_columns(
            pl.when(pl.col("test_time_s").is_finite())
            .then(pl.col("test_time_s"))
            .otherwise(None)
            .alias("test_time_s")
        ).drop_nulls("test_time_s")

    times = [float(t) for t in df["test_time_s"].to_list()]
    if not times:
        return df, warnings
    min_time = min(times)
    if abs(min_time) > 1e-12:
        df = df.with_columns((pl.col("test_time_s") - min_time).alias("test_time_s"))
        warnings.append("test_time_s was shifted to start at 0.")
        times = [float(t) for t in df["test_time_s"].to_list()]

    return df, warnings


def repair_bdf_frame(df: pl.DataFrame, *, policy: str = "warn") -> tuple[pl.DataFrame, list[str]]:
    """Compatibility wrapper for older callers; repairs BDS canonical fields."""
    return repair_bds_frame(df, policy=policy)


def _canonicalize_alias_map(aliases: dict[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
    mapped: dict[str, list[str]] = {}
    for key, values in aliases.items():
        canonical = canonical_label_for(key) or key
        mapped.setdefault(canonical, [])
        mapped[canonical].extend(values)
    return {key: tuple(values) for key, values in mapped.items()}


def _clean_raw_columns(raw: pl.DataFrame) -> pl.DataFrame:
    rename: dict[str, str] = {}
    seen: dict[str, int] = {}
    for col in raw.columns:
        clean = re.sub(r"[\t\"]+", "", str(col)).strip()
        clean = _normalize_header_unit_separator(clean)
        count = seen.get(clean, 0)
        seen[clean] = count + 1
        if count:
            clean = f"{clean}_{count + 1}"
        if clean != col:
            rename[col] = clean
    return raw.rename(rename) if rename else raw


def _normalize_header_unit_separator(header: str) -> str:
    match = re.match(
        r"^(.+?),\s*(s|sec|second|seconds|ms|h|hr|hour|hours|A|mA|V|mV|W|mW|Wh|mWh|Ah|mAh|As|C|degC|Ohm|Ohms|mOhm)$",
        header,
        flags=re.IGNORECASE,
    )
    if not match:
        return header
    base, unit = match.groups()
    if not re.search(r"[A-Za-z]", base):
        return header
    return f"{base.strip()}({unit.strip()})"


def _find_symbol_column(columns: list[str], label: str, used: set[str]) -> str | None:
    """The one symbol header (schema.symbol_label) that holds ``label``; None when there is none or more than one,
    which is then left to a profile."""
    found = [c for c in columns if c not in used and symbol_label(c) == label]
    return found[0] if len(found) == 1 else None


def _find_column(columns: list[str], candidates: tuple[str, ...]) -> str | None:
    exact = {str(c).strip().lower(): c for c in columns}
    for candidate in candidates:
        key = str(candidate).strip().lower()
        if key in exact:
            return exact[key]

    slugs = {_slug(c): c for c in columns}
    for candidate in candidates:
        key = _slug(candidate)
        # the slug drops a "%": a percentage, such as capacity as a share of the rating, is not the quantity itself
        if key in slugs and (_source_unit(str(slugs[key])) == "%") == (_source_unit(str(candidate)) == "%"):
            return slugs[key]
    return None


_KELVIN_SUFFIX = re.compile(
    r"^(?P<base>.*?[A-Za-z0-9\])])\s*(?:[_ ]\s*K|\(\s*K\s*\)|\[\s*K\s*\]|/\s*K|[_ (\[/]\s*kelvin\s*[)\]]?)$",
    flags=re.IGNORECASE,
)


def _kelvin_base(header: str) -> str | None:
    """The name of a temperature header that states kelvin (``Temperature_K``, ``T (K)``, ``Temp/K``,
    ``Temperature [kelvin]``), without the unit; None for any other header."""
    match = _KELVIN_SUFFIX.match(str(header).strip())
    if match is None:
        return None
    return match.group("base").strip() or None


def _find_kelvin_column(columns: list[str], candidates: tuple[str, ...], used: set[str]) -> str | None:
    """A header that names one of ``candidates`` with a kelvin unit, for a Celsius column that no header
    matched as written. Only the unit part differs from a known alias; the values are converted later."""
    for column in columns:
        if column in used:
            continue
        base = _kelvin_base(column)
        if base is not None and _find_column([base], candidates) is not None:
            return column
    return None


def _celsius_offset(unit: str | None) -> float | None:
    """What to add to a temperature in ``unit`` to give degrees Celsius: 0 for Celsius, -273.15 for kelvin,
    None for a unit this module does not convert."""
    if unit is None:
        return 0.0
    key = re.sub(
        r"[^a-z]", "", unit.lower()
    )  # ASCII letters only: "°C", "Â°C" (mis-decoded) and "deg C" all give c
    if key in {"c", "degc", "celsius", "degcelsius"}:
        return 0.0
    if key in {"k", "kelvin"}:
        return -273.15
    return None


def _convert_column(
    series: pl.Series,
    source: str,
    label: str,
    *,
    date_order: str | None = None,
    decimal_separator: str | None = None,
    embedded_unit: str | None = None,
) -> tuple[pl.Series, str | None, str | None]:
    unit = _source_unit(source)
    target_unit = LABEL_TO_SPEC[label].unit
    if target_unit == "degC":
        if _kelvin_base(source) is not None:
            unit = "K"
        numeric = _float_series(series, decimal_separator=decimal_separator)
        offset = _celsius_offset(unit)
        if offset:
            return (numeric + offset).alias(series.name), unit, f"unit conversion K to degC ({offset:+g})"
        return numeric, unit, "numeric"
    if label == "unix_time_s":
        numeric = _float_series(series, decimal_separator=decimal_separator)
        values = numeric.to_list()
        if any(v is not None for v in values):
            return numeric, unit, "numeric"
        parsed = _parse_unix_time(series.to_list(), date_order=date_order)
        return pl.Series(series.name, parsed, dtype=pl.Float64), unit, "parsed UTC timestamp"
    if label in {"date_time"}:
        return _string_series(series), unit, "string"
    if embedded_unit is not None:
        matches = [_EMBEDDED_MEASUREMENT.fullmatch(str(v).strip()) for v in series.to_list()]
        values = [m["value"] if m else None for m in matches]
        # A non-grouping fractional width supplies evidence for decimal commas.
        if decimal_separator is None and any(re.search(r",\d{1,2}$", v or "") for v in values):
            decimal_separator = ","
        factor = _unit_factor(embedded_unit, target_unit)
        numeric = _float_series(pl.Series(series.name, values), decimal_separator=decimal_separator)
        return numeric * factor, embedded_unit, f"units read from values; conversion x{factor:g}"
    if target_unit == "1":
        return _int_series(series, decimal_separator=decimal_separator), unit, "integer"
    if target_unit in {"s", "A", "V", "degC", "Ah", "Wh", "W", "ohm"}:
        factor = _unit_factor(unit, target_unit)
        if label in {"test_time_s", "step_time_s"}:
            numeric = _duration_series(series, numeric_factor=factor, decimal_separator=decimal_separator)
            if label == "test_time_s" and _slug(source) == "time" and _comma_clock(series):
                first = numeric[0]
                if first is not None:
                    return numeric - first, "s", "elapsed from first time-of-day value (comma fractions)"
            return (
                numeric,
                unit,
                f"numeric unit conversion x{factor:g}; formatted durations parsed as seconds",
            )
        numeric = _float_series(series, decimal_separator=decimal_separator)
        if factor != 1.0:
            numeric = (numeric * factor).alias(series.name)
            return numeric, unit, f"unit conversion x{factor:g}"
        return numeric, unit, "numeric"
    return series, unit, None


_ISO_CALENDAR_CLOCK = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}")
_COMMA_CLOCK = re.compile(r"^\d{1,2}:\d{2}:\d{2},\d{1,6}$")
_EMBEDDED_MEASUREMENT = re.compile(r"(?P<value>[+-]?\d+(?:[.,]\d+)?(?:[eE][+-]?\d+)?)\s*(?P<unit>m?[AV])")


def _wall_clock_source(raw: pl.DataFrame, profile: dict[str, list[str]]) -> str | None:
    wall = _find_column(raw.columns, tuple(profile.get("date_time", ())))
    elapsed = _find_column(raw.columns, tuple(profile.get("test_time_s", ())))
    if wall is not None:
        if wall == elapsed:
            raise ConversionError(
                "A profile cannot declare the same column as both date_time and elapsed time."
            )
        return wall
    clock = _find_column(raw.columns, ("time",))
    if clock is None or clock == elapsed:
        return None
    values = [str(value).strip() for value in raw[clock].drop_nulls().to_list() if str(value).strip()]
    return clock if values and all(_ISO_CALENDAR_CLOCK.match(value) for value in values) else None


def _comma_clock(series: pl.Series) -> bool:
    values = series.drop_nulls().to_list()
    return bool(values) and all(_COMMA_CLOCK.fullmatch(str(value).strip()) for value in values)


def find_embedded_actual_measurement(raw: pl.DataFrame, label: str) -> tuple[str, str] | None:
    """Resolve generic actual-value headers only with units in the readings."""
    actual_header = {"voltage_v": "U actual", "current_a": "I actual"}[label]
    source = _find_column(raw.columns, (actual_header,))
    if source is None:
        return None
    unit = _measurement_unit(raw[source], LABEL_TO_SPEC[label].unit)
    return (source, unit) if unit else None


def _measurement_unit(series: pl.Series, target: str) -> str | None:
    units = set()
    for value in series.drop_nulls().to_list():
        match = _EMBEDDED_MEASUREMENT.fullmatch(str(value).strip())
        if match is None or not match["unit"].endswith(target):
            return None
        units.add(match["unit"])
    return units.pop() if len(units) == 1 else None


def _derive_datetime_columns(
    output: dict[str, pl.Series],
    raw: pl.DataFrame,
    state: NormalizationState,
    *,
    date_order: str | None = None,
) -> None:
    if "unix_time_s" in output:
        return
    source = None
    if "date_time" in output:
        values = output["date_time"].to_list()
        source = "date_time"
    else:
        raw_source = _find_column(raw.columns, DATE_FALLBACK_COLUMNS)
        if raw_source is None:
            return
        values = raw[raw_source].to_list()
        source = raw_source

    unix_values = _parse_unix_time(values, date_order=date_order)
    if not any(v is not None for v in unix_values):
        state.warnings.append(f"Could not parse timestamps from {source}.")
        return
    output["unix_time_s"] = pl.Series("unix_time_s", unix_values, dtype=pl.Float64)
    state.provenance.append(
        ColumnProvenance("unix_time_s", source, source_unit=None, transform="parsed UTC timestamp")
    )


# -------------------------------------------------------------------- reading ambiguities
# Columns read as wall-clock dates when no alias names a date column (also used by _derive_datetime_columns).
DATE_FALLBACK_COLUMNS = ("DateTime", "Datetime", "Date Time", "Realtime", "Absolute Time")
_SLASH_DATE = re.compile(r"^\s*(\d{1,2})/(\d{1,2})/(\d{2,4})\b")
# A date reading agrees with the elapsed time when, at the records where the date changes, the median difference
# between its wall-clock step and the elapsed-time step is at most _DATE_AGREE_S, and the other reading's is at
# least _DATE_DISAGREE_S. Reading day and month the wrong way round turns a one-day step into weeks or months.
_DATE_AGREE_S = 3600.0
_DATE_DISAGREE_S = 43200.0


def _resolve_date_order(
    raw: pl.DataFrame,
    profile: dict[str, Any],
    profile_map: dict[str, Any],
    aliases: dict[str, tuple[str, ...]],
    state: NormalizationState,
    *,
    decimal_separator: str | None = None,
) -> tuple[str | None, dict[str, Any] | None]:
    """The day/month order for slash-separated dates (``06/02/2019``), and a record of how it was settled.

    A declared ``date_order`` wins. Otherwise the file decides when it can: a value above 12 in the first field
    means day first, in the second field month first. When every day and month is 12 or less, the two readings
    are compared with the elapsed test time where the date changes between consecutive records; the reading whose
    wall-clock steps agree with the elapsed steps is used. When the file cannot settle it (no date changes, no
    elapsed time, or both readings fit), dates are read month first, as before, and a warning says so. Each outcome
    is recorded as a validation issue (``date-order-inferred``, ``date-order-ambiguous`` or
    ``date-order-inconsistent``)."""
    declared = profile.get("date_order")
    if declared is not None:
        return declared, {"order": declared, "source": "profile"}
    column = _slash_date_column(raw, profile_map, aliases)
    if column is None:
        return None, None
    texts = [str(value) for value in raw[column].to_list() if value is not None]
    matches = [match for match in (_SLASH_DATE.match(text) for text in texts) if match]
    first_high = next((m.group(0).strip() for m in matches if int(m.group(1)) > 12), None)
    second_high = next((m.group(0).strip() for m in matches if int(m.group(2)) > 12), None)

    if first_high and second_high:
        message = (
            f"Dates in {column!r} put a value above 12 in the first field ({first_high!r}) and in the second "
            f"({second_high!r}), so no single day/month order fits them; each date was parsed on its own (month first where it can be). "
            "Check the source and set date_order in the profile."
        )
        state.warnings.append(message)
        state.issues.append(
            ValidationIssue(
                "warning",
                "date-order-inconsistent",
                message,
                column,
                {"column": column, "day_first_example": first_high, "month_first_example": second_high},
            )
        )
        return None, {"order": None, "source": "inconsistent", "column": column}
    if first_high or second_high:
        order = "dayfirst" if first_high else "monthfirst"
        example = first_high or second_high
        field_name = "first" if first_high else "second"
        message = f"Dates in {column!r} were read {_ORDER_TEXT[order]}: {example!r} has a value above 12 in the {field_name} field."
        state.issues.append(
            ValidationIssue(
                "info",
                "date-order-inferred",
                message,
                column,
                {
                    "column": column,
                    "order": order,
                    "basis": f"a value above 12 in the {field_name} field",
                    "example": example,
                },
            )
        )
        return order, {"order": order, "source": "inferred", "column": column, "basis": "value above 12"}

    if all(int(m.group(1)) == int(m.group(2)) for m in matches):
        return None, None  # every day equals its month, so both orders read the same dates
    values = raw[column].to_list()
    elapsed_column = _find_column(
        raw.columns,
        tuple(profile_map.get("test_time_s", ()))
        + tuple(aliases.get("test_time_s", ()))
        + aliases_for("test_time_s"),
    )
    mismatch: dict[str, float] = {}
    transitions = 0
    if elapsed_column is not None:
        elapsed, _, _ = _convert_column(
            raw[elapsed_column], elapsed_column, "test_time_s", decimal_separator=decimal_separator
        )
        elapsed_values = elapsed.to_list()
        days = [_date_part(value) for value in values]
        # consecutive records where the date changes and the test clock moved forward between them
        pairs = [
            i
            for i in range(len(values) - 1)
            if days[i] is not None
            and days[i + 1] is not None
            and days[i] != days[i + 1]
            and _forward_step(elapsed_values[i], elapsed_values[i + 1]) is not None
        ]
        if pairs:
            sample = [values[j] for i in pairs for j in (i, i + 1)]
            steps: dict[str, list[float]] = {}
            for order in ("dayfirst", "monthfirst"):
                walls = _parse_unix_time(sample, date_order=order)
                steps[order] = [
                    abs((b - a) - step)
                    for k, i in enumerate(pairs)
                    if (a := walls[2 * k]) is not None
                    and (b := walls[2 * k + 1]) is not None
                    and (step := _forward_step(elapsed_values[i], elapsed_values[i + 1])) is not None
                ]
            transitions = min(len(found) for found in steps.values())
            if transitions:
                mismatch = {order: sorted(found)[len(found) // 2] for order, found in steps.items()}
    if mismatch:
        agree = [o for o, m in mismatch.items() if m <= _DATE_AGREE_S]
        disagree = [o for o, m in mismatch.items() if m >= _DATE_DISAGREE_S]
        if len(agree) == 1 and len(disagree) == 1:
            order = agree[0]
            message = (
                f"Dates in {column!r} were read {_ORDER_TEXT[order]}: where the date changes ({transitions} "
                f"times), that reading's wall-clock steps agree with the elapsed time in {elapsed_column!r} "
                f"(median difference {mismatch[order]:.0f} s; the other reading is off by {mismatch[disagree[0]]:.0f} s)."
            )
            state.issues.append(
                ValidationIssue(
                    "info",
                    "date-order-inferred",
                    message,
                    column,
                    {
                        "column": column,
                        "order": order,
                        "basis": "agreement with the elapsed time",
                        "elapsed_column": elapsed_column,
                        "date_changes": transitions,
                        "median_difference_s": {k: round(v, 3) for k, v in mismatch.items()},
                    },
                )
            )
            return order, {"order": order, "source": "inferred", "column": column, "basis": "elapsed time"}

    reason = (
        "the elapsed time does not tell the two readings apart"
        if mismatch
        else "the date never changes within the file"
        if elapsed_column is not None
        else "the file has no elapsed-time column to compare with"
    )
    message = (
        f"Dates in {column!r} could be day-first or month-first: no day or month is above 12 and {reason}. "
        "They were read month-first; set date_order in the profile if they are day-first."
    )
    state.warnings.append(message)
    details: dict[str, Any] = {"column": column, "assumed": "monthfirst", "reason": reason}
    if mismatch:
        details["median_difference_s"] = {k: round(v, 3) for k, v in mismatch.items()}
    state.issues.append(ValidationIssue("warning", "date-order-ambiguous", message, column, details))
    return None, {"order": None, "source": "ambiguous", "column": column}


_ORDER_TEXT = {"dayfirst": "day first", "monthfirst": "month first"}


def _forward_step(start: Any, end: Any) -> float | None:
    """The elapsed time between two records, or None when either is missing or the test clock went back."""
    if start is None or end is None or not math.isfinite(start) or not math.isfinite(end) or end < start:
        return None
    return float(end - start)


def _date_part(value: Any) -> str | None:
    """The slash-separated date at the start of a value (``06/02/2019``), or None."""
    match = _SLASH_DATE.match(str(value)) if value is not None else None
    return match.group(0) if match else None


def _slash_date_column(
    raw: pl.DataFrame, profile_map: dict[str, Any], aliases: dict[str, tuple[str, ...]]
) -> str | None:
    """The column that will be read as the wall clock, if its values are slash-separated dates."""
    for candidates in (
        *(
            tuple(profile_map.get(label, ())) + tuple(aliases.get(label, ())) + aliases_for(label)
            for label in ("unix_time_s", "date_time")
        ),
        DATE_FALLBACK_COLUMNS,
    ):
        column = _find_column(raw.columns, candidates)
        if column is not None and any(
            _SLASH_DATE.match(str(value)) for value in raw[column].to_list() if value is not None
        ):
            return column
    return None


# Header words that say where a temperature sensor was: on the cell, or in the air around it. A header with a
# temperature word and words of one role only is read as that role; anything else is left as it is.
_TEMPERATURE_WORDS = {"temperature", "temp"}
_TEMPERATURE_ROLES = {
    "temperature_t1_deg_c": {"cell", "surface", "battery", "can", "skin", "body", "tab", "case"},
    "ambient_temperature_deg_c": {
        "chamber",
        "ambient",
        "oven",
        "climate",
        "environment",
        "environmental",
        "room",
        "air",
        "enclosure",
    },
}


def _map_temperature_roles(
    raw: pl.DataFrame,
    output: dict[str, pl.Series],
    state: NormalizationState,
    *,
    decimal_separator: str | None = None,
) -> None:
    """Read a temperature column that no alias or profile names from the words of its header:
    ``Temperature Cell [degC]`` as the cell (T1) temperature, ``Temperature Chamber [degC]`` as the ambient one.
    A role that a mapped column already fills is left alone; two headers claiming one role map neither
    (``temperature-role-ambiguous``). Each column read this way is recorded (``temperature-role-from-header``)
    with the word that decided it, for a person to confirm where the sensor was."""
    found: dict[str, list[tuple[str, str]]] = {}
    for column in raw.columns:
        if column in state.used_columns:
            continue
        words = set(re.findall(r"[a-z]+", str(column).lower()))
        if not words & _TEMPERATURE_WORDS:
            continue
        unit = _source_unit(column)
        if unit is not None and _kelvin_base(column) is None and _celsius_offset(unit) is None:
            continue  # a stated unit that is not a temperature unit this module converts
        roles = [label for label, keys in _TEMPERATURE_ROLES.items() if words & keys]
        if len(roles) == 1:
            found.setdefault(roles[0], []).append((column, sorted(words & _TEMPERATURE_ROLES[roles[0]])[0]))
    for label, columns in found.items():
        if label in output:
            continue
        if len(columns) > 1:
            names = [column for column, _ in columns]
            message = f"Several headers name the same temperature role ({label}): {names}; none was mapped. Set it in the profile."
            state.warnings.append(message)
            state.issues.append(
                ValidationIssue(
                    "warning",
                    "temperature-role-ambiguous",
                    message,
                    label,
                    {"canonical": label, "columns": names},
                )
            )
            continue
        column, word = columns[0]
        series, source_unit, transform = _convert_column(
            raw[column], column, label, decimal_separator=decimal_separator
        )
        output[label] = series.alias(label)
        state.used_columns.add(column)
        state.provenance.append(
            ColumnProvenance(
                label,
                column,
                source_unit=source_unit,
                transform=f"{transform}; role from the header word {word!r}",
            )
        )
        state.issues.append(
            ValidationIssue(
                "info",
                "temperature-role-from-header",
                f"{column!r} was read as {label} from the word {word!r} in its header; confirm where the sensor was.",
                label,
                {"column": column, "canonical": label, "word": word},
            )
        )


# A header that names a cycle counter: Cycle, Cyc#, Cycle Index, Cycle ID, Cycle Number, or Cycle with one letter
# (Maccor's Cycle P and Cycle C).
_CYCLE_HEADER = re.compile(r"^(?:cycle|cyc)(?:index|id|no|nr|num|number|count|counter|[a-z])?$")


def _check_cycle_columns(
    raw: pl.DataFrame, state: NormalizationState, *, decimal_separator: str | None = None
) -> None:
    """Report other columns that look like cycle counters beside the one read as ``cycle_index``. The choice is
    not changed: which column counts cycles depends on how the test program was written. When the chosen column
    holds one value throughout while another counts up, that is a warning (``cycle-column-constant``); other
    differing counters are recorded (``cycle-column-alternatives``)."""
    chosen = next((item.source for item in state.provenance if item.column == "cycle_index"), None)
    if chosen is None or chosen not in raw.columns:
        return
    chosen_stats = _counter_stats(raw[chosen], decimal_separator=decimal_separator)
    if chosen_stats is None:
        return
    alternatives = []
    for column in raw.columns:
        if column == chosen or column in state.used_columns or not _CYCLE_HEADER.match(_slug(column)):
            continue
        stats = _counter_stats(raw[column], decimal_separator=decimal_separator)
        if stats is not None and stats["values"] != chosen_stats["values"]:
            alternatives.append(stats)
    if not alternatives:
        return
    summary = [{k: v for k, v in stats.items() if k != "values"} for stats in alternatives]
    chosen_summary = {k: v for k, v in chosen_stats.items() if k != "values"}
    counting = [stats for stats in alternatives if stats["distinct"] > 1]
    if chosen_stats["distinct"] <= 1 and counting:
        best = counting[0]
        message = (
            f"The cycle number was read from {chosen!r}, which holds one value ({chosen_stats['min']}) throughout, while "
            f"{best['column']!r} counts {best['min']} to {best['max']}. Check which column counts cycles; if it is "
            f"{best['column']!r}, set columns.cycle_index in the profile."
        )
        state.warnings.append(message)
        state.issues.append(
            ValidationIssue(
                "warning",
                "cycle-column-constant",
                message,
                "cycle_index",
                {"chosen": chosen_summary, "alternatives": summary},
            )
        )
        return
    names = [stats["column"] for stats in alternatives]
    state.issues.append(
        ValidationIssue(
            "info",
            "cycle-column-alternatives",
            f"Besides {chosen!r}, {names} also look like cycle counters and hold other values; {chosen!r} was used.",
            "cycle_index",
            {"chosen": chosen_summary, "alternatives": summary},
        )
    )


def _counter_stats(series: pl.Series, *, decimal_separator: str | None = None) -> dict[str, Any] | None:
    """Distinct count, range and order of a column of whole numbers; None if it holds anything else."""
    numeric = _float_series(series, decimal_separator=decimal_separator)
    present = [value for value in numeric.to_list() if value is not None and math.isfinite(value)]
    if (
        not present
        or len(present) < series.len() - series.null_count()
        or any(value != int(value) for value in present)
    ):
        return None
    whole = [int(value) for value in present]
    return {
        "column": series.name,
        "distinct": len(set(whole)),
        "min": min(whole),
        "max": max(whole),
        "non_decreasing": all(b >= a for a, b in pairwise(whole)),
        "values": tuple(whole),
    }


def _derive_test_time(output: dict[str, pl.Series], state: NormalizationState) -> None:
    if "test_time_s" in output:
        return
    if "unix_time_s" in output:
        values = list(output["unix_time_s"].to_list())
        valid = [float(v) for v in values if v is not None and math.isfinite(float(v))]
        if valid:
            start = valid[0]
            derived = [None if v is None else float(v) - start for v in values]
            output["test_time_s"] = pl.Series("test_time_s", derived, dtype=pl.Float64)
            state.provenance.append(
                ColumnProvenance(
                    "test_time_s",
                    "unix_time_s",
                    source_unit="s",
                    transform="derived elapsed seconds from timestamp",
                )
            )
            return
    if "step_time_s" in output:
        step = [None if v is None else float(v) for v in output["step_time_s"].to_list()]
        output["test_time_s"] = pl.Series("test_time_s", _elapsed_from_step_time(step), dtype=pl.Float64)
        state.warnings.append(
            "No whole-test time or timestamp was found; reconstructed test_time_s from step time."
        )
        state.provenance.append(
            ColumnProvenance(
                "test_time_s",
                "step_time_s",
                source_unit="s",
                transform="cumulative non-negative step-time increments",
            )
        )


def _derive_power(output: dict[str, pl.Series], state: NormalizationState) -> None:
    if "power_w" in output:
        return
    if "voltage_v" in output and "current_a" in output:
        power = output["voltage_v"] * output["current_a"]
        output["power_w"] = power.alias("power_w")
        state.provenance.append(ColumnProvenance("power_w", "voltage_v|current_a", transform="V * I"))


def _apply_current_sign(
    output: dict[str, pl.Series],
    raw: pl.DataFrame,
    state: NormalizationState,
    current_sign: str,
    raw_current_sign: str,
) -> None:
    if current_sign == "preserve":
        _apply_raw_current_sign(output, state, current_sign, raw_current_sign)
        return

    status_source = _find_column(
        raw.columns,
        (
            "Status",
            "State",
            "Step State",
            "Step Type",
            "Type",
            "Mode",
            "MD",
            "Command",
            "Test step",
            "工步类型",
            "状态",
        ),
    )
    if status_source is None:
        if _apply_raw_current_sign(output, state, current_sign, raw_current_sign):
            return
        _warn_unverified_current_sign(
            state,
            f"The requested current sign is {current_sign}. "
            "No charge/discharge status or source sign convention was available. Current values were preserved.",
        )
        return

    current = [None if v is None else float(v) for v in output["current_a"].to_list()]
    labels = raw[status_source].to_list()
    statuses = [_classify_status(v) for v in labels]
    state.current_sign["direction_labels"] = _direction_labels(status_source, labels, statuses, current)
    unclassified = sum(
        status is None and value not in (None, 0.0) for value, status in zip(current, statuses, strict=True)
    )
    if not any(status in {"charge", "discharge"} for status in statuses):
        if any(status == "rest" for status in statuses):
            state.provenance.append(
                ColumnProvenance(
                    "current_a",
                    status_source,
                    transform=f"current sign preserved for rest-only rows under {current_sign}",
                )
            )
            state.current_sign["evidence"] = status_source
            if unclassified:
                state.current_sign["unclassified_nonzero_rows"] = unclassified
                _warn_unverified_current_sign(
                    state,
                    f"Status column {status_source} leaves {unclassified} nonzero current row(s) without "
                    "a recognized direction. Their values were preserved.",
                )
            else:
                state.current_sign["status"] = "rest-only"
            return
        if _apply_raw_current_sign(output, state, current_sign, raw_current_sign):
            state.warnings.append(
                f"Status column {status_source} had no recognizable charge/discharge labels; "
                "used adapter current sign convention."
            )
            return
        _warn_unverified_current_sign(
            state,
            f"Status column {status_source} had no recognizable charge/discharge labels. "
            "Current values were preserved.",
        )
        return

    signed: list[float | None] = []
    for value, status in zip(current, statuses, strict=True):
        if value is None:
            signed.append(None)
        elif status == "charge":
            signed.append(-abs(value) if current_sign == "discharge-positive" else abs(value))
        elif status == "discharge":
            signed.append(abs(value) if current_sign == "discharge-positive" else -abs(value))
        elif status == "rest":
            signed.append(value)
        elif (
            raw_current_sign in {"charge-positive", "discharge-positive"} and raw_current_sign != current_sign
        ):
            signed.append(-value)
        else:
            signed.append(value)
    output["current_a"] = pl.Series("current_a", signed, dtype=pl.Float64)
    state.provenance.append(
        ColumnProvenance("current_a", status_source, transform=f"current sign normalized to {current_sign}")
    )
    state.current_sign.update(effective_sign=current_sign, evidence=status_source, status="normalized")
    unknown_count = sum(status is None for status in statuses)
    if unknown_count:
        fallback = (
            "adapter convention"
            if raw_current_sign in {"charge-positive", "discharge-positive"}
            else "raw values"
        )
        if unclassified and fallback == "raw values":
            state.current_sign.update(
                effective_sign=None, status="partial", unclassified_nonzero_rows=unclassified
            )
            _warn_unverified_current_sign(
                state,
                f"Current sign is unverified for {unclassified} nonzero row(s) with an unrecognized "
                f"{status_source} value. Their current values were preserved.",
            )
        else:
            state.warnings.append(
                f"Status column {status_source} had {unknown_count} unrecognized rows. Used {fallback} for those rows."
            )


DIRECTION_LABELS_LISTED = 50
DIRECTION_LABEL_BASIS = (
    "BDS label vocabulary: single letters and words for charge (C, CHG, charge, CC, CV, ...), discharge "
    "(D, DCHG, discharge, ...) and rest (R, rest, idle, pause, OCV, ...); a value outside it is not classified "
    "and does not set the current sign. The vocabulary is BDS's reading of common tester labels, not the "
    "tester's documentation."
)


def _direction_labels(
    column: str, labels: list[Any], statuses: list[str | None], current: list[float | None]
) -> dict[str, Any]:
    """What each distinct value of the direction column was read as, with its row counts.

    ``direction`` is None for a value BDS does not classify; ``nonzero_current_rows`` says whether such a
    value matters for the sign (a label on zero-current rows does not).
    """
    entries: dict[Any, dict[str, Any]] = {}
    for label, status, value in zip(labels, statuses, current, strict=True):
        key = None if label is None else str(label).strip()
        entry = entries.setdefault(
            key, {"value": key, "direction": status, "rows": 0, "nonzero_current_rows": 0}
        )
        entry["rows"] += 1
        if value not in (None, 0.0):
            entry["nonzero_current_rows"] += 1
    ordered = sorted(entries.values(), key=lambda e: (-e["rows"], "" if e["value"] is None else e["value"]))
    out: dict[str, Any] = {
        "column": column,
        "basis": DIRECTION_LABEL_BASIS,
        "values": ordered[:DIRECTION_LABELS_LISTED],
    }
    if len(ordered) > DIRECTION_LABELS_LISTED:
        out["values_not_listed"] = len(ordered) - DIRECTION_LABELS_LISTED
    return out


def _warn_unverified_current_sign(state: NormalizationState, message: str) -> None:
    state.warnings.append(message)
    state.issues.append(
        ValidationIssue("warning", "current-sign-unverified", message, "current_a", dict(state.current_sign))
    )


def _apply_raw_current_sign(
    output: dict[str, pl.Series],
    state: NormalizationState,
    current_sign: str,
    raw_current_sign: str,
    *,
    source: str = "adapter raw_current_sign",
) -> bool:
    if raw_current_sign not in {"charge-positive", "discharge-positive"}:
        return False
    flip = current_sign not in {raw_current_sign, "preserve"}
    state.current_sign.update(
        effective_sign=raw_current_sign if current_sign == "preserve" else current_sign,
        evidence=source,
        status="normalized" if flip else "preserved",
    )
    if flip:
        output["current_a"] = (-output["current_a"]).alias("current_a")
        description = f"flipped from {raw_current_sign} to {current_sign}"
        if source == "profile.raw_current_sign":
            description = f"current sign {description} using the profile declaration"
        read = next((item for item in state.provenance if item.column == "current_a"), None)
        if read is not None and not source.startswith(("profile.", "adapter ")):
            # The evidence is a sentence, not a column: it belongs to the column the current was read from.
            read.transform = "; ".join(filter(None, [read.transform, f"{description} ({source})"]))
        else:
            state.provenance.append(ColumnProvenance("current_a", source, transform=description))
    elif source == "profile.raw_current_sign":
        state.provenance.append(
            ColumnProvenance(
                "current_a", source, transform=f"current sign declared as {raw_current_sign} in the profile"
            )
        )
    return True


def _parse_unix_time(values: list[Any], *, date_order: str | None = None) -> list[float | None]:
    cleaned: list[Any] = []
    for value in values:
        if value is None:
            cleaned.append(value)
            continue
        text = str(value).strip()
        if re.match(r"^\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}\s+\d{1,2}:\d{2}:\d{2}(?:\.\d+)?s$", text):
            text = text[:-1]
        cleaned.append(text)
    if date_order not in {None, "dayfirst", "monthfirst"}:
        raise ConversionError("date_order must be dayfirst or monthfirst.")
    values_series = pd.Series(cleaned, dtype="object")
    dotted = values_series.astype(str).str.match(r"^\d{1,2}\.\d{1,2}\.\d{4}")
    parsed = pd.to_datetime(
        values_series, errors="coerce", utc=True, format="mixed", dayfirst=date_order == "dayfirst"
    )
    if date_order is None and dotted.any():
        parsed.loc[dotted] = pd.to_datetime(
            values_series.loc[dotted], errors="coerce", utc=True, format="mixed", dayfirst=True
        )
    unix: list[float | None] = []
    for value in parsed:
        if pd.isna(value):
            unix.append(None)
        else:
            unix.append(value.to_pydatetime().replace(tzinfo=UTC).timestamp())

    finite = [v for v in unix if v is not None]
    if finite:
        feb_1970 = 2678400.0
        has_later = any(v > feb_1970 for v in finite)
        if has_later:
            unix = [None if v is not None and 0 <= v < feb_1970 else v for v in unix]
    return unix


def _elapsed_from_step_time(values: list[float | None]) -> list[float | None]:
    elapsed: list[float | None] = []
    total = 0.0
    previous: float | None = None
    for value in values:
        if value is None:
            elapsed.append(None)
            continue
        if previous is None:
            increment = max(value, 0.0)
        else:
            increment = value - previous
            if increment < 0:
                increment = max(value, 0.0)
        total += max(increment, 0.0)
        elapsed.append(total)
        previous = value
    if elapsed and elapsed[0] is not None:
        first = elapsed[0]
        elapsed = [None if v is None else v - first for v in elapsed]
    return elapsed


def _string_series(series: pl.Series) -> pl.Series:
    return pl.Series(
        series.name, [None if v is None else str(v).strip().strip('"') for v in series.to_list()]
    )


def _int_series(series: pl.Series, *, decimal_separator: str | None = None) -> pl.Series:
    return pl.Series(
        series.name,
        [
            None if (v := _parse_number(x, decimal_separator=decimal_separator)) is None else int(v)
            for x in series.to_list()
        ],
    )


def _float_series(series: pl.Series, *, decimal_separator: str | None = None) -> pl.Series:
    if series.dtype.is_numeric():
        return series.cast(pl.Float64).fill_nan(None)
    return pl.Series(
        series.name,
        [_parse_number(x, decimal_separator=decimal_separator) for x in series.to_list()],
        dtype=pl.Float64,
    )


def _duration_series(
    series: pl.Series, *, numeric_factor: float = 1.0, decimal_separator: str | None = None
) -> pl.Series:
    if series.dtype.is_numeric():
        return (series.cast(pl.Float64).fill_nan(None) * numeric_factor).alias(series.name)
    values: list[float | None] = []
    for value in series.to_list():
        numeric = _parse_number(value, decimal_separator=decimal_separator)
        values.append(numeric * numeric_factor if numeric is not None else _parse_duration(value))
    return pl.Series(series.name, values, dtype=pl.Float64)


def decimal_separator_from_cells(raw: pl.DataFrame) -> str | None:
    """The decimal mark of a table whose numeric cells show only one, or None.

    A comma counts only where it cannot be a thousands group: a fractional part other than three digits, or a
    scientific-notation mantissa. A table with dot decimals, read as such, lets ``1,000`` be a grouped integer.
    """
    sample = raw.head(32)
    marks: set[str] = set()
    comma_evidence = False
    for column in sample.columns:
        if sample[column].dtype.is_float():
            marks.add(".")
        elif sample[column].dtype == pl.String:
            for value in sample[column].drop_nulls():
                match = re.fullmatch(r"[+-]?\d+([,.])(\d+)([eE][+-]?\d+)?", value.strip())
                if match:
                    marks.add(match[1])
                    comma_evidence |= match[1] == "," and (len(match[2]) != 3 or match[3] is not None)
    if marks == {","}:
        return "," if comma_evidence else None
    return "." if marks == {"."} else None


def _parse_number(value: Any, *, decimal_separator: str | None = None) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and math.isnan(value):
            return None
        return float(value)
    text = str(value).strip(' "\t\x00').replace("\t", "")
    if text in {"", "-", "--", "nan", "NaN", "None"}:
        return None
    if decimal_separator == ",":
        text = text.replace(".", "").replace(",", ".")
    elif decimal_separator == ".":
        text = text.replace(",", "")
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            raise ConversionError(
                f"Mixed numeric separators in {text!r}; normalize the source locale explicitly."
            )
        text = text.replace(",", "")
    elif re.fullmatch(r"[+-]?\d{1,3},\d{3}", text):
        raise ConversionError(
            f"Ambiguous numeric value {text!r}: normalize the decimal/thousands separator explicitly."
        )
    elif re.search(r"\d,\d", text):
        text = text.replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def _parse_duration(value: Any) -> float | None:
    if isinstance(value, timedelta):
        return value.total_seconds()
    numeric = _parse_number(value)
    if numeric is not None:
        return numeric
    if value is None:
        return None
    text = str(value).strip(' "\t\x00')
    if _COMMA_CLOCK.fullmatch(text):
        text = text.replace(",", ".")
    match = re.match(r"^\s*(\d+)(?:d\s+| days?\s+|-)(\d+):(\d+):(\d+(?:\.\d+)?)\s*$", text)
    if match:
        days, hours, minutes = map(int, match.groups()[:3])
        seconds = float(match.group(4))
        return days * 86400 + hours * 3600 + minutes * 60 + seconds
    if ":" in text:
        parts = text.split(":")
        try:
            nums = [float(part) for part in parts]
        except ValueError:
            return None
        if len(nums) == 3:
            hours, minutes, seconds = nums
            return hours * 3600 + minutes * 60 + seconds
        if len(nums) == 4:
            days, hours, minutes, seconds = nums
            return days * 86400 + hours * 3600 + minutes * 60 + seconds
    return None


def _source_unit(source: str) -> str | None:
    text = source.strip()
    slug = _slug(text)
    suffix_units = (
        ("microamps", "µA"),
        ("microamp", "µA"),
        ("milliamps", "mA"),
        ("milliamp", "mA"),
        ("millivolts", "mV"),
        ("millivolt", "mV"),
        ("milliohms", "mohm"),
        ("milliohm", "mohm"),
        ("microa", "µA"),
        ("millia", "mA"),
        ("milliv", "mV"),
        ("mah", "mAh"),
        ("mwh", "mWh"),
        ("kwh", "kWh"),
        ("mohm", "mohm"),
        ("ma", "mA"),
        ("mv", "mV"),
        ("ah", "Ah"),
        ("wh", "Wh"),
    )
    for suffix, unit in suffix_units:
        if slug.endswith(suffix):
            return unit
    if "millisecond" in slug or slug.endswith("milliseconds") or slug.endswith("msec"):
        return "ms"
    if slug.endswith("second") or slug.endswith("seconds"):
        return "s"
    if slug.endswith("hour") or slug.endswith("hours"):
        return "h"
    if slug.endswith("ampere"):
        return "A"
    if slug.endswith("volt"):
        return "V"
    separated = re.search(r"[_\.]([AV])$", text, flags=re.IGNORECASE)
    if separated:
        return separated[1].upper()
    match = re.search(r"\(([^)]+)\)|\[([^\]]+)\]|/\s*([A-Za-z0-9Ω°µμ.]+)\s*$", text)
    if not match:
        return None
    unit = next(group for group in match.groups() if group)
    normalized = (
        unit.replace("Ω", "ohm")
        .replace("Ω", "ohm")
        .replace("°C", "degC")
        .replace("Â°C", "degC")
        .replace("�C", "degC")
        .replace("℃", "degC")
        .replace("癈", "degC")
        .replace("Ąć", "degC")
        .replace("¡æ", "degC")
        .replace("μ", "µ")
        .replace("A.h", "Ah")
        .replace("W.h", "Wh")
        .replace("Ohms", "ohm")
        .replace("Ohm", "ohm")
    )
    lower = normalized.strip().lower()
    if lower == "decimal hours":
        return "h"
    if lower == "hours in hh:mm:ss.xxx":
        return "hours in hh:mm:ss.xxx"
    if lower in {"seconds", "second"}:
        return "s"
    if lower in {"minutes", "minute"}:
        return "min"
    return normalized


def _unit_factor(source_unit: str | None, target_unit: str) -> float:
    if not source_unit or source_unit == target_unit:
        return 1.0
    key = (source_unit.lower().replace(" ", ""), target_unit.lower())
    factors = {
        ("ma", "a"): 1e-3,
        ("µa", "a"): 1e-6,
        ("ua", "a"): 1e-6,
        ("mv", "v"): 1e-3,
        ("mah", "ah"): 1e-3,
        ("ma.h", "ah"): 1e-3,
        ("mahr", "ah"): 1e-3,
        ("mahrs", "ah"): 1e-3,
        ("ma*h", "ah"): 1e-3,
        ("ahr", "ah"): 1.0,
        ("ahrs", "ah"): 1.0,
        ("a*h", "ah"): 1.0,
        ("mwh", "wh"): 1e-3,
        ("kwh", "wh"): 1e3,
        ("mw.h", "wh"): 1e-3,
        ("mwhr", "wh"): 1e-3,
        ("mwhrs", "wh"): 1e-3,
        ("mw*h", "wh"): 1e-3,
        ("whr", "wh"): 1.0,
        ("whrs", "wh"): 1.0,
        ("w*h", "wh"): 1.0,
        ("mw", "w"): 1e-3,
        ("h", "s"): 3600.0,
        ("hr", "s"): 3600.0,
        ("hour", "s"): 3600.0,
        ("hours", "s"): 3600.0,
        ("decimalhours", "s"): 3600.0,
        ("hoursinhh:mm:ss.xxx", "s"): 1.0,
        ("min", "s"): 60.0,
        ("minute", "s"): 60.0,
        ("minutes", "s"): 60.0,
        ("ms", "s"): 1e-3,
        ("sec", "s"): 1.0,
        ("secs", "s"): 1.0,
        ("second", "s"): 1.0,
        ("seconds", "s"): 1.0,
        ("c", "degc"): 1.0,
        ("degc", "degc"): 1.0,
        ("celsius", "degc"): 1.0,
        ("degcelsius", "degc"): 1.0,
        ("ohm", "ohm"): 1.0,
        ("ohms", "ohm"): 1.0,
        ("o", "ohm"): 1.0,
        ("mohm", "ohm"): 1e-3,
        ("mω", "ohm"): 1e-3,
        ("kohm", "ohm"): 1e3,
    }
    return factors.get(key, 1.0)


def _classify_status(value: Any) -> str | None:
    text = str(value).strip().lower()
    if not text:
        return None
    if text in {"c", "chg"} or ("charge" in text and "dis" not in text):
        return "charge"
    if text in {"d", "dchg"} or "discharge" in text or "dch" in text:
        return "discharge"
    if re.search(r"(?:^|[_ -])chg(?:$|[_ -])", text):
        return "charge"
    if text in {"r", "rest", "idle", "pause", "pau", "ocv", "open circuit"} or "rest" in text:
        return "rest"
    if text in {
        "cha",
        "ch",
        "charging",
        "cc",
        "cv",
        "cccv",
        "cc_cv",
        "充电",
        "恒流充电",
        "恒压充电",
        "恒流恒压充电",
    }:
        return "charge"
    if text in {"dis", "discharging", "放电", "恒流放电", "恒压放电"}:
        return "discharge"
    if text in {"静置", "搁置"}:
        return "rest"
    return None


def _slug(value: str) -> str:
    return "".join(character for character in str(value).lower() if character.isalnum())


def _repair_operations(df: pl.DataFrame) -> list[str]:
    operations: list[str] = []
    if df.is_empty() or "test_time_s" not in df.columns:
        return operations

    required_present = [c for c in REQUIRED_COLUMNS if c in df.columns]
    if required_present:
        mask = pl.any_horizontal([pl.col(c).is_null() for c in required_present])
        dropped = df.filter(mask).height
        if dropped:
            operations.append(f"Would drop {dropped} rows with null required values.")

    try:
        times_series = df["test_time_s"].cast(pl.Float64, strict=False)
    except Exception:
        operations.append("Would coerce test_time_s to numeric and drop invalid rows.")
        return operations

    times_raw = times_series.to_list()
    non_finite = sum(t is not None and not math.isfinite(float(t)) for t in times_raw)
    if non_finite:
        operations.append(f"Would drop {non_finite} rows with non-finite test_time_s.")

    times = [float(t) for t in times_raw if t is not None and math.isfinite(float(t))]
    if not times:
        return operations
    if any(after < before for before, after in pairwise(times)):
        operations.append("Backward test times were retained in source order for validation.")
        return operations
    min_time = min(times)
    if abs(min_time) > 1e-12:
        operations.append("Would shift test_time_s to start at 0.")
    return operations
