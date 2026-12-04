"""Corroborate NEWARE record clocks with independent, instrument-reported step charge."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from contextlib import suppress
from itertools import pairwise
from pathlib import Path
from typing import Any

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
    rows = (row for row in worksheet.iter_rows() if any(cell.value is not None for cell in row))
    next(rows, None)
    cells = next(rows, ())
    return _fixed_decimal_quanta(zip(headers, (cell.number_format for cell in cells), strict=False), frame)


def xls_capacity_quanta(path: Path, sheet: str, frame: Any) -> dict[str, float]:
    """Use the BIFF cell formats for the same precision check as XLSX."""
    import xlrd

    with suppress(xlrd.XLRDError), xlrd.open_workbook(path, on_demand=True, formatting_info=True) as workbook:
        worksheet = workbook.sheet_by_name(sheet)
        first = next(
            (i for i in range(1, worksheet.nrows) if any(v != "" for v in worksheet.row_values(i))), None
        )
        if first is None:
            return {}
        formats = []
        for column in range(worksheet.ncols):
            xf = workbook.xf_list[worksheet.cell_xf_index(first, column)]
            cell_format = workbook.format_map.get(xf.format_key)
            formats.append(cell_format.format_str if cell_format else "")
        return _fixed_decimal_quanta(zip(frame.columns, formats, strict=False), frame)
    return {}


def _fixed_decimal_quanta(formats: Iterable[tuple[str, str]], frame: Any) -> dict[str, float]:
    result: dict[str, float] = {}
    for name, format_string in formats:
        if not (_scale(name, _CURRENT) or _scale(name, _CAPACITY)):
            continue
        fmt = re.fullmatch(r"0(?:\.(0+))?", str(format_string))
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
    source: str,
    column: str,
    expected: float,
    integrated: float,
    tolerance: float,
    step: int,
    *,
    warnings: list[str],
    counter_intervals: list[dict[str, Any]] | None = None,
    timed_intervals: int = 1,
) -> dict[str, Any]:
    supplement = math.fsum(item["capacity_ah"] for item in counter_intervals or ())
    timed_expected = expected - supplement
    status = "checked"
    if counter_intervals:
        status = "counter_assisted" if timed_intervals else "counter_only"
    difference = integrated - timed_expected
    if timed_intervals and abs(difference) > tolerance:
        status = "mismatch"
        message = (
            f"NEWARE capacity mismatch in step occurrence {step}: integrated {integrated:.10g} Ah, "
            f"{source} {column} reports {timed_expected:.10g} Ah over the compared intervals, "
            f"tolerance {tolerance:.4g} Ah."
        )
        warnings.append(message)
    result = {
        "status": status,
        "source": source,
        "column": column,
        "integrated_ah": integrated,
        "instrument_ah": expected,
        "difference_ah": difference if timed_intervals else None,
        "tolerance_ah": tolerance,
    }
    if counter_intervals:
        result.update(
            instrument_timed_ah=timed_expected,
            counter_supplement_ah=supplement,
            combined_ah=integrated + supplement,
            counter_intervals=counter_intervals,
        )
    return result


def _ambiguous_intervals(dt: Any) -> list[int]:
    """Include intervals bordering interior clock ties to avoid counting one clock tick twice."""
    ties = [i for i, duration in enumerate(dt) if duration == 0]
    if not ties:
        return []
    last_timed = max((i for i, duration in enumerate(dt) if duration > 0), default=-1)
    ambiguous = set(ties)
    for i in ties:
        if i < last_timed:
            if i:
                ambiguous.add(i - 1)
            ambiguous.add(i + 1)
    return sorted(ambiguous)


def check_step_capacity(
    records: Any,
    steps: Any,
    seconds: Any,
    pd: Any,
    *,
    resolution: float,
    warnings: list[str],
) -> dict[str, Any]:
    """Compare same-direction sampled currents against source counters without crossing a step boundary."""
    from .neware import _STEP_TYPE_COLUMNS, NewareAdapter, _duration_to_seconds, _first_existing, _record_span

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
    type_col = _first_existing(records.columns, _STEP_TYPE_COLUMNS)
    time_col = _first_existing(records.columns, NewareAdapter.column_aliases["step_time_s"])
    total_col = _first_existing(records.columns, ("Total Time", "Test Time"))
    record_id = _first_existing(records.columns, NewareAdapter.column_aliases["record_index"])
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
        cycle_id = _first_existing(records.columns, NewareAdapter.column_aliases["cycle_index"])
        step_id = _first_existing(records.columns, NewareAdapter.column_aliases["step_index"])
        step_number = _first_existing(records.columns, ("Step Number",))
        if time_col is None and (step_id is None or records[step_id].isna().any()):
            return _unchecked("The records have no verifiable step boundaries.")
        starts = pd.Series(False, index=records.index)
        if time_col is not None:
            times = records[time_col].map(_duration_to_seconds)
            if times.isna().any():
                return _unchecked("Time in step is incomplete.")
            starts |= times.diff() < 0
        for col in (type_col, cycle_id, step_id, step_number):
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
            **_record_span(rows, 0, -1, record_id),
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
        if min(dt) < 0:
            item["unchecked"].append("Time reverses inside this occurrence.")
            continue
        amps = abs(current)
        midpoint = (amps[:-1] + amps[1:]) / 2
        ambiguous = _ambiguous_intervals(dt)
        timed_dt = dt.copy()
        timed_dt[ambiguous] = 0
        timed_intervals = int((timed_dt > 0).sum())
        integrated = math.fsum(midpoint * timed_dt) / 3600
        item.update(
            timed_intervals=timed_intervals,
            ambiguous_intervals=[
                {
                    **_record_span(rows, i, i + 1, record_id),
                    "reported_duration_s": float(dt[i]),
                }
                for i in ambiguous
            ],
        )
        # The endpoint envelope covers left-, right- and trapezoid sampling of a
        # change contained between the two measured endpoint currents.
        allowance = float(sum(abs(amps[1:] - amps[:-1]) * timed_dt) / 7200)
        # For rounded timestamps a perturbation of +/- half a tick at each time
        # enters adjacent trapezoids with opposite signs.
        tick = min((_clock_quantum(rows[c]) for c in (time_col, total_col) if c), default=0)
        timed_midpoint = midpoint * (timed_dt > 0)
        allowance += (
            tick
            * (timed_midpoint[0] + timed_midpoint[-1] + sum(abs(timed_midpoint[1:] - timed_midpoint[:-1])))
            / 7200
        )
        allowance += quanta.get(current_col, 0) * current_scale * math.fsum(timed_dt) / 7200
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
            supplements = []
            for i, interval in zip(ambiguous, item["ambiguous_intervals"], strict=True):
                increment = _counter_change(col, float(values[i + 1] - values[i]), mode) * scale
                counter_rounding = (
                    quanta.get(col, 0) + math.ulp(values[i]) + math.ulp(values[i + 1])
                ) * scale
                peak = max(amps[i], amps[i + 1]) + quanta.get(current_col, 0) * current_scale / 2
                possible = peak * (dt[i] + resolution) / 3600 + counter_rounding
                if increment < 0 or increment > possible + 4 * math.ulp(possible):
                    item["unchecked"].append(
                        f"Counter {col} is inconsistent with clock resolution at rows "
                        f"{interval['first_row']}-{interval['last_row']}."
                    )
                    break
                supplements.append({**interval, "capacity_ah": increment})
                limit += counter_rounding
            else:
                item["comparisons"].append(
                    _comparison(
                        "record",
                        col,
                        change,
                        integrated,
                        limit,
                        ordinal,
                        warnings=warnings,
                        counter_intervals=supplements,
                        timed_intervals=timed_intervals,
                    )
                )
        for col in step_caps:
            if not _in_scope(col, mode):
                continue
            if ambiguous:
                item["unchecked"].append(f"Summary {col} spans intervals without independent timing.")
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
                    warnings=warnings,
                )
            )
        if not item["comparisons"] and not item["unchecked"]:
            item["unchecked"].append("No direction-compatible instrument capacity.")
    for item in items:
        comparisons = {c["status"] for c in item["comparisons"]}
        if "mismatch" in comparisons:
            item["status"] = "mismatch"
        elif comparisons == {"counter_only"}:
            # every interval of the step came from counter increments: nothing was checked independently
            item["status"] = "counter_only"
        elif comparisons.intersection({"counter_assisted", "counter_only"}):
            item["status"] = "counter_assisted"
        elif not comparisons:
            item["status"] = "not_assessable"
        else:
            item["status"] = "partial" if item["unchecked"] else "checked"
    statuses = {item["status"] for item in items}
    count = sum(any(c["status"] != "counter_only" for c in item["comparisons"]) for item in items)
    assisted_steps = sum(item["status"] == "counter_assisted" for item in items)
    counter_only_steps = sum(item["status"] == "counter_only" for item in items)
    if assisted_steps:
        warnings.append(
            f"NEWARE capacity uses instrument counter increments in {assisted_steps} step occurrence(s) "
            "where clock resolution limits the interval calculation."
        )
    if counter_only_steps:
        warnings.append(
            f"NEWARE capacity was not checked independently in {counter_only_steps} step occurrence(s): "
            "clock resolution left no timed interval, so only instrument counter increments were used."
        )
    # The file takes the weakest step: a step checked only from counter increments, or not at all,
    # makes the file partial even when other steps needed counter help.
    if "mismatch" in statuses:
        status = "mismatch"
    elif not count:
        status = "counter_only" if counter_only_steps else "not_assessable"
    elif counter_only_steps or statuses & {"partial", "not_assessable"}:
        # a counter-assisted step's note that its summary spans untimed intervals is not a gap
        status = "partial"
    elif "counter_assisted" in statuses:
        status = "counter_assisted"
    else:
        status = "checked"
    return {
        "status": status,
        "checked_steps": count,
        "counter_only_steps": counter_only_steps,
        "record_column": record_id,
        "steps": items,
    }
