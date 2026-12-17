"""Regular time-sampling checks and interpolation for time-series tables."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

import polars as pl

from .exceptions import ConversionError
from .reports import ValidationIssue

TIME_SAMPLING_POLICIES = ("none", "warn", "repair")
TIME_SAMPLING_INTERPOLATION_METHODS = ("linear", "forward-fill", "backward-fill", "nearest")

_FLOAT_DTYPES = {pl.Float32, pl.Float64}
_INTEGER_DTYPES = {
    pl.Int8,
    pl.Int16,
    pl.Int32,
    pl.Int64,
    pl.UInt8,
    pl.UInt16,
    pl.UInt32,
    pl.UInt64,
}


@dataclass
class TimeSamplingResult:
    data: pl.DataFrame
    metadata: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    validation_issues: list[ValidationIssue] = field(default_factory=list)
    repair_operations: list[str] = field(default_factory=list)


def apply_time_sampling_policy(
    df: pl.DataFrame,
    *,
    policy: str = "warn",
    expected_interval_s: float | None = None,
    interpolation_method: str = "linear",
    tolerance: float = 0.1,
    max_inserted_rows: int = 100_000,
) -> TimeSamplingResult:
    """Detect missing samples on a regular time grid and optionally interpolate them."""
    policy = _normalize_policy(policy)
    method = _normalize_interpolation(interpolation_method)
    if tolerance < 0:
        raise ConversionError("time_sampling_tolerance must be non-negative.")
    if max_inserted_rows < 0:
        raise ConversionError("time_sampling_max_inserted_rows must be non-negative.")

    metadata: dict[str, Any] = {
        "policy": policy,
        "interpolation_method": method,
        "tolerance_fraction": tolerance,
        "expected_interval_s": expected_interval_s,
        "status": "not-checked" if policy == "none" else "checked",
        "original_rows": df.height,
        "output_rows": df.height,
    }
    if policy == "none":
        return TimeSamplingResult(df, metadata)
    if "test_time_s" not in df.columns:
        metadata["status"] = "no-time-column"
        return TimeSamplingResult(df, metadata)
    if df.height < 3 and expected_interval_s is None:
        metadata["status"] = "insufficient-data"
        return TimeSamplingResult(df, metadata)

    times = _numeric_times(df)
    if times is None:
        metadata["status"] = "invalid-time-column"
        return TimeSamplingResult(df, metadata)
    deltas = [b - a for a, b in pairwise(times)]
    backward = any(delta < 0 for delta in deltas)
    tied = deltas.count(0.0)
    if tied and not backward:
        metadata["tied_intervals"] = tied
    # Only positive intervals provide evidence for the warn-only sampling grid.
    if backward or (tied and policy != "warn"):
        metadata["status"] = "non-increasing-time"
        return TimeSamplingResult(df, metadata)

    observed = [delta for delta in deltas if delta > 0] if tied else deltas
    if tied and (not observed or (expected_interval_s is None and len(observed) < 2)):
        metadata["status"] = "insufficient-data"
        return TimeSamplingResult(df, metadata)
    expected, confidence = _expected_interval(
        observed, expected_interval_s=expected_interval_s, tolerance=tolerance
    )
    metadata["expected_interval_s"] = expected
    metadata["interval_confidence"] = confidence
    by_step = _step_sampling(df, times, deltas, tolerance) if expected_interval_s is None else None
    if by_step is not None:
        gaps, intervals, unchecked = by_step
        metadata.update(
            expected_interval_s=None,
            interval_confidence=None,
            interval_source="inferred-within-steps",
            observed_intervals_s=intervals,
            unchecked_intervals=unchecked,
        )
        basis = "using intervals inferred within individual steps"
    else:
        if expected is None or (
            expected_interval_s is None and (len(observed) >= 4 or tied) and confidence < 0.5
        ):
            metadata["status"] = "irregular-interval"
            return TimeSamplingResult(df, metadata)
        if expected <= 0 or not math.isfinite(expected):
            metadata["status"] = "invalid-expected-interval"
            return TimeSamplingResult(df, metadata)
        metadata["interval_source"] = "declared" if expected_interval_s is not None else "inferred-global"
        gaps = _sampling_gaps(times, expected=expected, tolerance=tolerance)
        basis = f"using an expected interval of {_format_seconds(expected)} s"
    missing_points = sum(int(gap["missing_count"]) for gap in gaps)
    metadata["missing_points"] = missing_points
    records = df["record_index"] if "record_index" in df.columns else None
    metadata["gaps"] = [_public_gap(gap, records) for gap in gaps[:50]]
    metadata["gaps_truncated"] = len(gaps) > 50
    if missing_points == 0:
        metadata["status"] = "no-gaps-in-checked-steps" if by_step is not None else "no-gaps"
        return TimeSamplingResult(df, metadata)

    warning = (
        f"Time sampling check identified {missing_points} possible missing sample point(s) {basis}. "
        "A longer interval alone does not establish data loss."
    )
    if tied:
        warning += f" {tied} interval(s) with equal source timestamps were left out of the check."
    issue = ValidationIssue(
        "warning",
        "missing-sample-timepoints",
        warning,
        "test_time_s",
    )
    if policy == "warn":
        metadata["status"] = "gaps-detected"
        return TimeSamplingResult(df, metadata, warnings=[warning], validation_issues=[issue])
    repairable_gaps = [gap for gap in gaps if not _crosses_segment_boundary(df, int(gap["index"]))]
    skipped_points = missing_points - sum(int(gap["missing_count"]) for gap in repairable_gaps)
    metadata["boundary_skipped_points"] = skipped_points
    if skipped_points:
        warning += f" Skipped {skipped_points} points across cycle/step boundaries."
        issue.message = warning
    inserted_points = missing_points - skipped_points
    if not inserted_points:
        metadata["status"] = "boundary-gaps-not-repaired"
        return TimeSamplingResult(df, metadata, warnings=[warning], validation_issues=[issue])

    if inserted_points > max_inserted_rows:
        metadata["status"] = "too-many-gaps-not-repaired"
        warning = (
            f"{warning} Automatic interpolation was skipped because it would insert "
            f"{inserted_points} rows, above the configured limit of {max_inserted_rows}."
        )
        issue.message = warning
        return TimeSamplingResult(df, metadata, warnings=[warning], validation_issues=[issue])

    repaired = _insert_interpolated_rows(df, times, repairable_gaps, method=method)
    operation = (
        f"Inserted {inserted_points} interpolated sample row(s) on the test_time_s grid "
        f"using {method} interpolation."
    )
    metadata["status"] = "partially-repaired" if skipped_points else "repaired"
    metadata["output_rows"] = repaired.height
    metadata["inserted_rows"] = inserted_points
    return TimeSamplingResult(
        repaired,
        metadata,
        warnings=[warning],
        validation_issues=[issue],
        repair_operations=[operation],
    )


def _normalize_policy(policy: str) -> str:
    normalized = str(policy).strip().lower().replace("_", "-")
    if normalized not in TIME_SAMPLING_POLICIES:
        raise ConversionError(
            "Unsupported time_sampling_policy "
            f"{policy!r}. Supported policies: {', '.join(TIME_SAMPLING_POLICIES)}."
        )
    return normalized


def _normalize_interpolation(method: str) -> str:
    normalized = str(method).strip().lower().replace("_", "-")
    aliases = {"ffill": "forward-fill", "bfill": "backward-fill"}
    normalized = aliases.get(normalized, normalized)
    if normalized not in TIME_SAMPLING_INTERPOLATION_METHODS:
        raise ConversionError(
            "Unsupported time_sampling_interpolation "
            f"{method!r}. Supported methods: {', '.join(TIME_SAMPLING_INTERPOLATION_METHODS)}."
        )
    return normalized


def _numeric_times(df: pl.DataFrame) -> list[float] | None:
    casted = df["test_time_s"].cast(pl.Float64, strict=False)
    if casted.null_count() != df["test_time_s"].null_count():
        return None
    values = casted.to_list()
    if any(value is None or not math.isfinite(float(value)) for value in values):
        return None
    return [float(value) for value in values]


def _expected_interval(
    deltas: list[float],
    *,
    expected_interval_s: float | None,
    tolerance: float,
) -> tuple[float | None, float]:
    if not deltas:
        return None, 0.0
    if expected_interval_s is not None:
        expected = float(expected_interval_s)
        if expected <= 0 or not math.isfinite(expected):
            raise ConversionError("time_sampling_interval_s must be a positive finite value.")
        return expected, _interval_confidence(deltas, expected, tolerance)

    rounded_counts: dict[float, int] = {}
    for delta in deltas:
        if delta <= 0 or not math.isfinite(delta):
            continue
        rounded = round(delta, 9)
        rounded_counts[rounded] = rounded_counts.get(rounded, 0) + 1
    if not rounded_counts:
        return None, 0.0
    top_count = max(rounded_counts.values())
    if top_count == 1 and len(deltas) < 3:
        return None, 0.0
    expected = min(
        rounded_counts,
        key=lambda value: (-rounded_counts[value], value),
    )
    return expected, _interval_confidence(deltas, expected, tolerance)


def _interval_confidence(deltas: list[float], expected: float, tolerance: float) -> float:
    if not deltas:
        return 0.0
    tolerance_abs = max(1e-9, abs(expected) * tolerance)
    hits = sum(abs(delta - expected) <= tolerance_abs for delta in deltas)
    return hits / len(deltas)


def _step_sampling(
    df: pl.DataFrame, times: list[float], deltas: list[float], tolerance: float
) -> tuple[list[dict[str, Any]], list[float], int] | None:
    """Identify distinct, stable logging intervals across contiguous programme steps."""
    if "step_index" not in df.columns:
        return None
    key_columns = [name for name in ("cycle_index", "step_index") if name in df.columns]
    keys = df.select(key_columns).iter_rows()
    cuts = [0]
    for index, (before, after) in enumerate(pairwise(keys), start=1):
        if before != after:
            cuts.append(index)
    cuts.append(len(times))
    if len(cuts) < 3:
        return None
    observed: list[float] = []
    windows: list[tuple[int, int, float]] = []
    checked = 0
    for start, stop in pairwise(cuts):
        local = [delta for delta in deltas[start : stop - 1] if delta > 0]
        if len(local) < 4:
            continue
        interval, confidence = _expected_interval(local, expected_interval_s=None, tolerance=tolerance)
        if interval is None or confidence < 0.8:
            continue
        windows.append((start, stop, interval))
        checked += len(local)
        if not any(abs(interval - seen) <= max(1e-9, min(interval, seen) * tolerance) for seen in observed):
            observed.append(interval)
    if len(observed) < 2:
        return None
    gaps = [
        gap
        for start, stop, interval in windows
        for gap in _sampling_gaps(
            times[start:stop], expected=interval, tolerance=tolerance, index_offset=start
        )
    ]
    return gaps, sorted(observed), len(deltas) - deltas.count(0.0) - checked


def _sampling_gaps(
    times: list[float], *, expected: float, tolerance: float, index_offset: int = 0
) -> list[dict[str, Any]]:
    gaps: list[dict[str, Any]] = []
    tolerance_abs = max(1e-9, abs(expected) * tolerance)
    for index, (start, end) in enumerate(pairwise(times), start=index_offset):
        delta = end - start
        if delta <= expected + tolerance_abs:
            continue
        multiples = round(delta / expected)
        if multiples <= 1:
            continue
        if abs(delta - (multiples * expected)) > tolerance_abs:
            continue
        gaps.append(
            {
                "index": index,
                "start_time_s": start,
                "end_time_s": end,
                "observed_interval_s": delta,
                "missing_count": multiples - 1,
                "_interval_s": expected,
            }
        )
    return gaps


def _public_gap(gap: dict[str, Any], records: pl.Series | None = None) -> dict[str, Any]:
    times = [
        gap["start_time_s"] + gap["_interval_s"] * step
        for step in range(1, min(int(gap["missing_count"]), 20) + 1)
    ]
    index = gap["index"]
    return {
        "start_row": index,
        "end_row": index + 1,
        "start_record": records[index] if records is not None else None,
        "end_record": records[index + 1] if records is not None else None,
        "start_time_s": gap["start_time_s"],
        "end_time_s": gap["end_time_s"],
        "observed_interval_s": gap["observed_interval_s"],
        "missing_count": gap["missing_count"],
        "missing_times_s": times[:20],
        "missing_times_truncated": gap["missing_count"] > 20,
    }


def _crosses_segment_boundary(df: pl.DataFrame, index: int) -> bool:
    for column in ("cycle_index", "step_index"):
        if column not in df.columns:
            continue
        previous, following = df[column][index], df[column][index + 1]
        if previous is None or following is None or previous != following:
            return True
    if "step_time_s" in df.columns:
        previous, following = df["step_time_s"][index], df["step_time_s"][index + 1]
        if previous is None or following is None or following < previous:
            return True
    return False


def _insert_interpolated_rows(
    df: pl.DataFrame,
    times: list[float],
    gaps: list[dict[str, Any]],
    *,
    method: str,
) -> pl.DataFrame:
    rows = df.to_dicts()
    schema = df.schema
    gaps_by_index = {int(gap["index"]): gap for gap in gaps}
    output: list[dict[str, Any]] = []
    for index, row in enumerate(rows[:-1]):
        output.append(row)
        gap = gaps_by_index.get(index)
        if gap is None:
            continue
        next_row = rows[index + 1]
        start = times[index]
        end = times[index + 1]
        for step in range(1, int(gap["missing_count"]) + 1):
            missing_time = start + gap["_interval_s"] * step
            output.append(
                _interpolated_row(
                    row,
                    next_row,
                    float(missing_time),
                    start_time=start,
                    end_time=end,
                    schema=schema,
                    method=method,
                )
            )
    output.append(rows[-1])
    output_schema = {
        column: pl.Float64 if _is_continuous_numeric(column, dtype) else dtype
        for column, dtype in schema.items()
    }
    return pl.DataFrame(output, schema=output_schema, strict=False).select(df.columns)


def _interpolated_row(
    previous: dict[str, Any],
    following: dict[str, Any],
    time_s: float,
    *,
    start_time: float,
    end_time: float,
    schema: dict[str, pl.DataType],
    method: str,
) -> dict[str, Any]:
    row: dict[str, Any] = {}
    ratio = (time_s - start_time) / (end_time - start_time)
    for column, dtype in schema.items():
        if column == "test_time_s":
            row[column] = time_s
            continue
        if column == "record_index":
            row[column] = None
            continue
        row[column] = _interpolate_value(
            column,
            previous.get(column),
            following.get(column),
            ratio=ratio,
            dtype=dtype,
            method=method,
        )
    return row


def _interpolate_value(
    column: str,
    previous: Any,
    following: Any,
    *,
    ratio: float,
    dtype: pl.DataType,
    method: str,
) -> Any:
    if previous is None and following is None:
        return None
    if previous is None:
        return following if method in {"backward-fill", "nearest"} else None
    if following is None:
        return previous if method in {"forward-fill", "nearest"} else None
    if method == "forward-fill":
        return previous
    if method == "backward-fill":
        return following
    if method == "nearest":
        return previous if ratio <= 0.5 else following
    if _is_continuous_numeric(column, dtype):
        try:
            return float(previous) + ratio * (float(following) - float(previous))
        except (TypeError, ValueError):
            return previous if ratio <= 0.5 else following
    if previous == following:
        return previous
    return previous if ratio <= 0.5 else following


def _is_continuous_numeric(column: str, dtype: pl.DataType) -> bool:
    if dtype not in _FLOAT_DTYPES and dtype not in _INTEGER_DTYPES:
        return False
    if column in {"cycle_index", "step_index", "record_index"}:
        return False
    if column in {"unix_time_s", "step_time_s"}:
        return True
    if column.endswith(("_s", "_v", "_a", "_w", "_ah", "_wh", "_ohm")):
        return True
    lowered = column.lower()
    return any(token in lowered for token in ("temperature", "resistance", "soc", "capacity", "energy"))


def _format_seconds(value: float) -> str:
    return f"{value:.9g}"
