"""Validation for normalized time-series data frames."""

from __future__ import annotations

import math
from itertools import pairwise

import polars as pl

from .reports import ValidationIssue, ValidationReport
from .schema import (
    BDS_SCHEMA_VERSION,
    OPTIONAL_COLUMNS,
    REQUIRED_COLUMNS,
    SUPPORTED_SCHEMA_VERSIONS,
)


def validate(
    df: pl.DataFrame,
    schema_version: str = BDS_SCHEMA_VERSION,
    strict: bool = True,
) -> ValidationReport:
    """Report data integrity independently of whether the caller raises on errors."""
    issues: list[ValidationIssue] = []
    columns = list(df.columns)

    if schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        issues.append(
            ValidationIssue(
                "error",
                "unsupported-schema-version",
                f"Unsupported schema version {schema_version}; expected {BDS_SCHEMA_VERSION}.",
            )
        )

    if df.is_empty():
        issues.append(ValidationIssue("error", "empty-dataframe", "Dataframe has no rows."))

    for column in REQUIRED_COLUMNS:
        if column not in columns:
            issues.append(
                ValidationIssue(
                    "error", "missing-required-column", f"Missing required column {column}.", column
                )
            )

    for column in REQUIRED_COLUMNS:
        if column not in columns:
            continue
        nulls = df[column].null_count()
        if nulls:
            issues.append(
                ValidationIssue(
                    "error", "null-required-values", f"{column} contains {nulls} null values.", column
                )
            )
        if column in {"test_time_s", "voltage_v", "current_a"}:
            casted = df[column].cast(pl.Float64, strict=False)
            failed = casted.null_count() - df[column].null_count()
            if failed > 0:
                issues.append(
                    ValidationIssue(
                        "error", "non-numeric-required", f"{column} has {failed} non-numeric values.", column
                    )
                )
            non_finite = sum(not math.isfinite(float(v)) for v in casted.drop_nulls().to_list())
            if non_finite:
                issues.append(
                    ValidationIssue(
                        "error",
                        "non-finite-required",
                        f"{column} contains {non_finite} non-finite values.",
                        column,
                    )
                )

    if "test_time_s" in columns and not df.is_empty():
        times = [float(v) for v in df["test_time_s"].cast(pl.Float64, strict=False).drop_nulls().to_list()]
        if len(times) != df.height:
            issues.append(
                ValidationIssue(
                    "error",
                    "invalid-test-time",
                    "test_time_s could not be parsed for every row.",
                    "test_time_s",
                )
            )
        elif any(not math.isfinite(t) for t in times):
            issues.append(
                ValidationIssue(
                    "error",
                    "non-finite-test-time",
                    "test_time_s contains non-finite values.",
                    "test_time_s",
                )
            )
        else:
            issues.extend(_time_order_issues(df, times))

    for column in OPTIONAL_COLUMNS:
        if column not in columns:
            issues.append(
                ValidationIssue(
                    "warning", "missing-optional-column", f"Optional column {column} is absent.", column
                )
            )

    valid = not any(issue.level == "error" for issue in issues)
    return ValidationReport(valid, schema_version, df.height, columns, issues)


def _time_order_issues(df: pl.DataFrame, times: list[float]) -> list[ValidationIssue]:
    ties = []
    reversals = []
    records = df["record_index"] if "record_index" in df.columns else None
    jumps = []
    if records is not None and records.dtype.is_integer():
        jumps = [
            i
            for i, (a, b) in enumerate(pairwise(records), start=2)
            if a is not None and b is not None and b > a + 1
        ]
    for row, (previous, current) in enumerate(pairwise(times), start=2):
        if current == previous:
            ties.append(row)
        elif current < previous:
            reversals.append(row)

    out = []
    for rows, level, code, message in (
        (
            jumps,
            "warning",
            "record-index-jump",
            "Nonconsecutive record identifiers. Check the export numbering.",
        ),
        (ties, "warning", "source-time-ties", "Equal timestamps were retained in original record order."),
        (reversals, "error", "backward-test-time", "test_time_s goes backwards in original record order."),
    ):
        if not rows:
            continue
        intervals = []
        for row in rows[:1000]:
            interval = {
                "first_row": row - 1,
                "last_row": row,
                "first_time_s": times[row - 2],
                "last_time_s": times[row - 1],
            }
            if records is not None:
                interval.update(first_record=records[row - 2], last_record=records[row - 1])
            intervals.append(interval)
        out.append(
            ValidationIssue(
                level,
                code,
                message,
                "record_index" if code == "record-index-jump" else "test_time_s",
                {
                    "count": len(rows),
                    "intervals": intervals,
                    "intervals_truncated": len(rows) > len(intervals),
                },
            )
        )
    return out
