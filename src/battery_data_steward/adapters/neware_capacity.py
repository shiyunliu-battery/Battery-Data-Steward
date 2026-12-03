"""Corroborate NEWARE record clocks with independent, instrument-reported step charge."""

from __future__ import annotations

import math
import re
from itertools import pairwise
from typing import Any

from ..exceptions import InconsistentSourceError
from .normalization import _classify_status

_CURRENT = re.compile(r"(?:current|curr?|电流)[(\[](m?a)[)\]]", re.I)
_CAPACITY = re.compile(
    r"(capacity|netdischargecapacity|chg\.?capacity|dchg\.?capacity|chargecapacity|dischargecapacity|capacitancechg|capacitancedchg|充电容量|放电容量)[(\[](m?ah)[)\]]",
    re.I,
)
_DURATION = re.compile(r"(?:\d+:){2,3}\d{1,2}(?:\.(\d+))?")


def _scale(column: str, pattern: re.Pattern[str]) -> float:
    """Return the declared unit multiplier, or zero for an unrecognized header."""
    match = pattern.fullmatch(re.sub(r"[\s_]", "", str(column)))
    if match is None:
        return 0.0
    return 0.001 if match.groups()[-1].lower().startswith("m") else 1.0


def capacity_quanta(worksheet: Any, headers: list[str], frame: Any) -> dict[str, float]:
    """Read fixed-decimal export formats and cap their allowance at the precision of stored numbers.

    General, scientific and custom formats carry no fixed-quantum allowance. This
    second iterator reads only the header and first nonempty data row.
    """
    result: dict[str, float] = {}
    rows = (row for row in worksheet.iter_rows() if any(cell.value is not None for cell in row))
    next(rows, None)
    cells = next(rows, ())
    for name, cell in zip(headers, cells, strict=False):
        if not (_scale(name, _CURRENT) or _scale(name, _CAPACITY)):
            continue
        fmt = re.fullmatch(r"0(?:\.(0+))?", str(cell.number_format))
        if fmt is None:
            continue
        quantum = 10.0 ** -len(fmt[1] or "")
        for value in frame[name].dropna():
            try:
                n = float(value) / quantum
            except (ValueError, TypeError):
                break
            if not math.isfinite(n) or abs(n - round(n)) > max(1e-7, 2 * math.ulp(n)):
                break
        else:
            result[name] = quantum
    return result


def _unchecked(reason: str) -> dict[str, Any]:
    return {"status": "not_assessable", "reason": reason, "steps": []}


def _clock_quantum(series: Any) -> float:
    """Finest explicit text precision among the step's source clock readings, in seconds."""
    ticks = []
    for text in series.dropna().unique():
        match = _DURATION.fullmatch(str(text).strip())
        if match is None:
            return 0.0
        ticks.append(10.0 ** -len(match[1] or ""))
    return min(ticks, default=0.0)


def _in_scope(name: str, mode: str | None) -> bool:
    key = re.sub(r"[^a-z\u4e00-\u9fff]", "", name.lower())
    if key.startswith("netdischarge"):
        return mode in {"charge", "discharge", "rest"}
    if key.startswith(("discharge", "dchg", "capacitancedchg", "放电")):
        return mode in {"discharge", "rest"}
    if key.startswith(("charge", "chg", "capacitancechg", "充电")):
        return mode in {"charge", "rest"}
    return True


def _counter_change(column: str, value: float, mode: str | None) -> float:
    # NEWARE's net discharge counter is signed: charging reduces the counter.
    # A per-direction or unsigned step counter reports a magnitude.
    if re.sub(r"[\s_]", "", column.lower()).startswith("netdischarge"):
        return -value if mode == "charge" else value
    return abs(value)


def _comparison(
    source: str, column: str, expected: float, integrated: float, tolerance: float, step: int
) -> dict[str, Any]:
    if abs(expected - integrated) > tolerance:
        raise InconsistentSourceError(
            f"NEWARE capacity mismatch in step occurrence {step}: integrated {integrated:.10g} Ah, "
            f"{source} {column} reports {expected:.10g} Ah, tolerance {tolerance:.4g} Ah."
        )
    return {
        "source": source,
        "column": column,
        "integrated_ah": integrated,
        "instrument_ah": expected,
        "tolerance_ah": tolerance,
    }


def check_step_capacity(records: Any, steps: Any, seconds: Any, pd: Any) -> dict[str, Any]:
    """Compare same-direction sampled currents against source counters without crossing a step boundary."""
    from .neware import _duration_to_seconds, _first_existing

    if seconds is None:
        return _unchecked("No verified elapsed-time axis.")
    current_cols = [str(c) for c in records if _scale(c, _CURRENT)]
    if len(current_cols) != 1:
        return _unchecked("A single current column with explicit A or mA units is required.")
    record_caps = [str(c) for c in records if _scale(c, _CAPACITY)]
    step_caps = [] if steps is None else [str(c) for c in steps if _scale(c, _CAPACITY)]
    if not record_caps and not step_caps:
        return _unchecked("No instrument capacity column with declared Ah or mAh units.")
    current_col = current_cols[0]
    current_scale = _scale(current_col, _CURRENT)
    type_col = _first_existing(records.columns, ("Step Type", "Status"))
    time_col = _first_existing(records.columns, ("Time", "Step Time", "Step Time(h:min:s.ms)"))
    total_col = _first_existing(records.columns, ("Total Time", "Test Time"))
    step_time = (
        None
        if steps is None
        else _first_existing(steps.columns, ("Step Time", "Time", "Step Time(h:min:s.ms)"))
    )
    verified = "__bds_step_row" in records.columns
    if verified:
        groups = records["__bds_step_row"]
    else:
        # Without a summary match, compare only a record counter, using recorded
        # IDs or a complete time-in-step column to detect successive occurrences.
        ids = [
            _first_existing(records.columns, (key, alias))
            for key, alias in (("Cycle ID", "Cycle Index"), ("Step ID", "Step Index"))
        ]
        if time_col is None and (ids[1] is None or records[ids[1]].isna().any()):
            return _unchecked("The records have no verifiable step boundaries.")
        starts = pd.Series(False, index=records.index)
        if time_col is not None:
            times = records[time_col].map(_duration_to_seconds)
            if times.isna().any():
                return _unchecked("Time in step is incomplete.")
            starts |= times.diff() < 0
        for col in (type_col, *ids):
            if col is not None:
                starts |= records[col].ne(records[col].shift())
        starts.iloc[0] = True
        groups = starts.cumsum() - 1

    items = []
    quanta = records.attrs.get("neware_quanta", {})
    summary_quanta = {} if steps is None else steps.attrs.get("neware_quanta", {})
    frame = records.assign(__bds_elapsed=seconds)
    for occurrence, rows in frame.groupby(groups, sort=False):
        ordinal = int(occurrence) + 1
        mode = _classify_status(rows[type_col].iloc[0]) if type_col is not None else None
        current = pd.to_numeric(rows[current_col], errors="coerce").to_numpy(dtype=float) * current_scale
        elapsed = rows["__bds_elapsed"].to_numpy(dtype=float)
        item: dict[str, Any] = {
            "occurrence": ordinal,
            "samples": len(rows),
            "comparisons": [],
            "unchecked": [],
        }
        items.append(item)
        if len(current) < 2 or not all(map(math.isfinite, current)) or not all(map(math.isfinite, elapsed)):
            item["unchecked"].append("Fewer than two complete time and current samples.")
            continue
        if min(current) < 0 < max(current):
            item["unchecked"].append("The current changes sign within this occurrence.")
            continue
        dt = elapsed[1:] - elapsed[:-1]
        if min(dt) < 0 or elapsed[-1] <= elapsed[0]:
            item["unchecked"].append("No increasing time interval covers this occurrence.")
            continue
        amps = abs(current)
        midpoint = (amps[:-1] + amps[1:]) / 2
        integrated = math.fsum(midpoint * dt) / 3600
        # The endpoint envelope covers left-, right- and trapezoid sampling of a
        # change contained between the two measured endpoint currents.
        allowance = float(sum(abs(amps[1:] - amps[:-1]) * dt) / 7200)
        # For rounded timestamps a perturbation of +/- half a tick at each time
        # enters adjacent trapezoids with opposite signs.
        tick = min((_clock_quantum(rows[c]) for c in (time_col, total_col) if c), default=0)
        allowance += tick * (midpoint[0] + midpoint[-1] + sum(abs(midpoint[1:] - midpoint[:-1]))) / 7200
        allowance += quanta.get(current_col, 0) * current_scale * (elapsed[-1] - elapsed[0]) / 7200
        # Protect only against floating-point rounding when the instrument declares no resolution.
        allowance += 4 * math.ulp(integrated)
        for col in record_caps:
            if not _in_scope(col, mode):
                continue
            scale = _scale(col, _CAPACITY)
            values = pd.to_numeric(rows[col], errors="coerce").to_numpy(dtype=float)
            if not all(map(math.isfinite, values)):
                item["unchecked"].append(f"Incomplete record counter: {col}.")
                continue
            if not (all(b >= a for a, b in pairwise(values)) or all(b <= a for a, b in pairwise(values))):
                item["unchecked"].append(f"Record counter {col} resets or reverses within the step.")
                continue
            change = _counter_change(col, float(values[-1] - values[0]), mode) * scale
            limit = float(
                allowance + (quanta.get(col, 0) + math.ulp(values[0]) + math.ulp(values[-1])) * scale
            )
            item["comparisons"].append(_comparison("record", col, change, integrated, limit, ordinal))
        for col in step_caps:
            if not _in_scope(col, mode):
                continue
            if not verified or time_col is None or step_time is None:
                item["unchecked"].append(f"Summary {col} has no verified step or endpoint coverage.")
                continue
            summary = steps.iloc[int(occurrence)]
            duration = _duration_to_seconds(summary[step_time])
            start = _duration_to_seconds(rows[time_col].iloc[0])
            end = _duration_to_seconds(rows[time_col].iloc[-1])
            if duration is None or start != 0 or end != duration:
                item["unchecked"].append(f"Recorded samples do not cover both endpoints of summary {col}.")
                continue
            measured = pd.to_numeric(summary[col], errors="coerce")
            if not math.isfinite(measured):
                item["unchecked"].append(f"Missing summary counter: {col}.")
                continue
            scale = _scale(col, _CAPACITY)
            limit = float(allowance + summary_quanta.get(col, 0) * scale / 2)
            item["comparisons"].append(
                _comparison(
                    "step",
                    col,
                    _counter_change(col, float(measured), mode) * scale,
                    integrated,
                    limit,
                    ordinal,
                )
            )
        if not item["comparisons"] and not item["unchecked"]:
            item["unchecked"].append("No direction-compatible instrument capacity.")
    count = sum(bool(item["comparisons"]) for item in items)
    status = "checked" if items and all(not item["unchecked"] for item in items) else "partial"
    return {
        "status": status if count else "not_assessable",
        "checked_steps": count,
        "steps": items,
    }
