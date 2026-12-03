"""Keep what a NEWARE record-layout export says outside its record sheets.

A NEWARE test exported to Excel is one main workbook that holds every sheet (``unit``, ``test``,
``cycle``, ``step``, ``record``, ``log``, ...) and, when the records do not fit, continuation
workbooks that hold only ``record`` sheets. The adapter joins the record sheets into one table. This
module reads the other sheets of every workbook of the test and returns them as written: key/value
cells, the programmed step plan, the instrument's step and cycle summaries and its event log. Each
value keeps the file, sheet and row it came from. Nothing is interpreted: a nominal capacity written
as "-" stays "-", and a plan row is not turned into a mode or set point.

It compares clock readings for matched events and records differences between workbook and
record endpoints separately. It does not change the recorded timestamps.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import re
from collections import Counter
from collections.abc import Callable
from contextlib import suppress
from itertools import pairwise
from pathlib import Path
from typing import Any

# the source_context envelope; consumers read this, not NEWARE sheet names
SOURCE_CONTEXT_VERSION = "bds-source-context/0.1"
MAX_TABLE_ROWS = 100_000  # rows kept per table; row_count gives the full length
CLOCK_OFFSET_WARNING_S = 60.0  # offsets at or above this are reported as a warning

_TABLE_ROLES = {"step": "instrument_steps", "cycle": "instrument_cycles", "log": "events", "idle": "idle"}
_ONSET_COLUMNS = ("oneset date", "onset date", "absolute start time", "start date", "start time")
_EVENT_TIME_COLUMNS = ("time", "date", "date time", "absolute time")
_EVENT_RECORD_COLUMNS = ("datapoint", "data point", "record id", "record number", "data serial number")
_SAMPLE_EVENTS = {"step start point data", "step end point data"}
_PLAN_INDEX_COLUMNS = {"step index", "step id"}
_PLAN_TYPE_COLUMNS = {"step name", "step type"}
_NUMBER = re.compile(r"^[-+]?(\d+(\.\d*)?|\.\d+)([eE][-+]?\d+)?$")


def _plain(value: Any) -> Any:
    """A JSON value for one cell, as written."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, int):
        return value
    if isinstance(value, dt.datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, dt.timedelta):
        return str(value)
    return str(value)


def _filled(row: tuple) -> list[tuple[int, Any]]:
    return [(i, value) for i, cell in enumerate(row) if (value := _plain(cell)) is not None]


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and not _NUMBER.fullmatch(value.strip())


def _sheet_rows(path: Path, sheet: str) -> list[tuple]:
    if path.suffix.lower() == ".xlsx":
        from openpyxl import load_workbook

        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            worksheet = workbook[sheet]
            with suppress(Exception):
                worksheet.reset_dimensions()  # some writers record a wrong sheet size
            return [tuple(row) for row in worksheet.iter_rows(values_only=True)]
        finally:
            workbook.close()
    import xlrd

    with xlrd.open_workbook(path, on_demand=True) as workbook:
        worksheet = workbook.sheet_by_name(sheet)
        rows = []
        for index in range(worksheet.nrows):
            values: list[Any] = []
            for cell in worksheet.row(index):
                if cell.ctype in {xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK}:
                    values.append(None)
                elif cell.ctype == xlrd.XL_CELL_DATE:
                    values.append(xlrd.xldate_as_datetime(cell.value, workbook.datemode))
                elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                    values.append(bool(cell.value))
                elif cell.ctype == xlrd.XL_CELL_ERROR:
                    values.append(xlrd.error_text_from_code.get(cell.value, cell.value))
                else:
                    values.append(cell.value)
            rows.append(tuple(values))
        return rows


def workbook_labels(paths: list[Path]) -> dict[Path, str]:
    """How the report names each workbook: its file name, or, when two workbooks of a test share a
    name, its path relative to their common folder. Never an absolute path, so the same workbooks give
    the same report on any machine."""
    names = [path.name for path in paths]
    if len(set(names)) == len(names):
        return {path: path.name for path in paths}
    resolved = {path: path.resolve() for path in paths}
    base = Path(os.path.commonpath([str(r.parent) for r in resolved.values()]))
    return {path: resolved[path].relative_to(base).as_posix() for path in paths}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _table(
    file: str,
    sheet: str,
    title: str | None,
    header_index: int | None,
    header: list[tuple[int, Any]],
    body: list[tuple[int, tuple]],
) -> dict[str, Any]:
    headings = dict(header)
    positions = sorted(
        set(headings) | {i for _, row in body for i, value in enumerate(row) if value is not None}
    )
    rows = [
        {"row": index + 1, "values": [_plain(row[j]) if j < len(row) else None for j in positions]}
        for index, row in body[:MAX_TABLE_ROWS]
    ]
    return {
        "file": file,
        "sheet": sheet,
        "title": title,
        "header_row": None if header_index is None else header_index + 1,
        "columns": [str(headings[i]) if i in headings else "" for i in positions],
        "column_numbers": [i + 1 for i in positions],
        "row_count": len(body),
        "truncated": len(body) > MAX_TABLE_ROWS,
        "rows": rows,
    }


def parse_information_sheet(file: str, sheet: str, rows: list[tuple]) -> dict[str, list[dict[str, Any]]]:
    """Extract documented NEWARE sections and retain other cells with worksheet coordinates."""
    entries: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    filled_rows = [(i, _filled(r)) for i, r in enumerate(rows)]
    sheet_key = sheet.strip().lower()

    def at(index: int, column: int) -> dict[str, Any]:
        return {"file": file, "sheet": sheet, "row": index + 1, "column": column + 1}

    def note(index: int, column: int, value: Any) -> None:
        notes.append({"text": str(value), "value": value, "at": at(index, column)})

    def entry(index: int, key_column: int, key: Any, values: list[tuple[int, Any]]) -> dict[str, Any]:
        result = {
            "key": str(key).strip(),
            "value": [v for _, v in values] if len(values) > 1 else (values[0][1] if values else None),
            "at": at(index, key_column),
            "value_columns": [i + 1 for i, _ in values],
        }
        if key != result["key"]:
            result["source_key"] = key
        return result

    if sheet_key not in {"unit", "test"}:
        body = [(i, rows[i]) for i, f in filled_rows if f]
        if len(body) == 1 and len(filled_rows[body[0][0]][1]) == 1:
            index, _ = body.pop()
            ((column, value),) = filled_rows[index][1]
            note(index, column, value)
        elif body:
            index, _ = body[0]
            first = filled_rows[index][1]
            if sheet_key in _TABLE_ROLES and len(first) >= 4 and all(_is_text(v) for _, v in first):
                tables.append(_table(file, sheet, None, index, first, body[1:]))
            else:
                tables.append(_table(file, sheet, None, None, [], body))
        return {"entries": entries, "tables": tables, "notes": notes}

    votes: Counter[tuple[int, ...]] = Counter()
    for _, filled in filled_rows:
        if 4 <= len(filled) <= 6 and len(filled) % 2 == 0 and all(_is_text(v) for _, v in filled[0::2]):
            votes[tuple(c for c, _ in filled[0::2])] += 1
    key_columns = max(votes, key=lambda k: (votes[k], -k[0])) if votes else ()

    title: str | None = None
    i = 0
    while i < len(rows):
        filled = filled_rows[i][1]
        if not filled:
            i += 1
            continue
        if len(filled) == 1:
            column, value = filled[0]
            title = str(value)
            note(i, column, value)
            i += 1
            continue
        names = {str(v).strip().lower() for _, v in filled}
        if sheet_key == "test" and names & _PLAN_INDEX_COLUMNS and names & _PLAN_TYPE_COLUMNS:
            index_column = next(c for c, v in filled if str(v).strip().lower() in _PLAN_INDEX_COLUMNS)
            k = i + 1
            while k < len(rows) and _record_number(dict(filled_rows[k][1]).get(index_column)) is not None:
                k += 1
            body = [(j, rows[j]) for j in range(i + 1, k)]
            tables.append(_table(file, sheet, title, i, filled, body))
            title = None
            i = k
            continue
        if sheet_key == "unit" and {"time", "current", "voltage"} <= names and i + 1 < len(rows):
            values = dict(filled_rows[i + 1][1])
            for column, name in filled:
                item = entry(i + 1, column, name, [(column, values[column])] if column in values else [])
                entries.append({**item, "key_at": at(i, column), "group": title})
            extra = [(column, value) for column, value in values.items() if column not in dict(filled)]
            for column, value in extra:
                note(i + 1, column, value)
            title = None
            i += 2
            continue
        cells = dict(filled)
        bounds = [*key_columns, 1 << 30]
        if (
            key_columns
            and filled[0][0] == key_columns[0]
            and all(_is_text(cells[c]) for c in key_columns if c in cells)
            and all(sum(1 for c, _ in filled if a < c < b) <= 1 for a, b in pairwise(bounds))
        ):
            for n, column in enumerate(key_columns):
                key = cells.get(column)
                if key is None:
                    continue
                end = key_columns[n + 1] if n + 1 < len(key_columns) else 1 << 30
                values = [(c, v) for c, v in filled if column < c < end]
                entries.append(entry(i, column, key, values))
        else:
            column, key = filled[0]
            entries.append(entry(i, column, key, filled[1:]))
        title = None
        i += 1
    return {"entries": entries, "tables": tables, "notes": notes}


def _role(sheet: str, table: dict[str, Any]) -> str:
    clean = sheet.strip().lower()
    if clean in _TABLE_ROLES:
        return _TABLE_ROLES[clean]
    columns = {c.strip().lower() for c in table["columns"]}
    if clean == "test" and columns & _PLAN_INDEX_COLUMNS and columns & _PLAN_TYPE_COLUMNS:
        return "programme"
    return "other"


def _first_datetime(value: Any) -> dt.datetime | None:
    if isinstance(value, str):
        with suppress(ValueError):
            return dt.datetime.fromisoformat(value.strip().replace("/", "-"))
    return None


def _record_number(value: Any) -> int | None:
    if isinstance(value, (int, float, str)) and not isinstance(value, bool):
        with suppress(ValueError, OverflowError):
            number = float(value)
            if number.is_integer():
                return int(number)
    return None


def _column(table: dict[str, Any], names: tuple[str, ...]) -> int | None:
    lowered = [c.strip().lower() for c in table["columns"]]
    return next((lowered.index(n) for n in names if n in lowered), None)


ClockReference = tuple[Any, dict[str, Any]]


def _clock_comparison(
    reference_name: str,
    reference: ClockReference,
    compared_name: str,
    compared: ClockReference,
    basis: str,
) -> dict[str, Any] | None:
    reference_value, reference_at = reference
    value, at = compared
    reference_date = _first_datetime(_plain(reference_value))
    date = _first_datetime(_plain(value))
    if reference_date is None or date is None or (reference_date.tzinfo is None) != (date.tzinfo is None):
        return None
    return {
        "compared": [reference_name, compared_name],
        "seconds": (date - reference_date).total_seconds(),
        "basis": basis,
        "at": [reference_at, at],
    }


def _clock_evidence(
    context: dict[str, Any],
    record_endpoints: dict[str, ClockReference],
    first_step_at: dict[str, Any] | None,
    record_clock: Callable[[int], ClockReference | None] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Separate matched event timestamps from differences between distinct landmarks."""
    landmarks: list[dict[str, Any]] = []
    offsets: list[dict[str, Any]] = []
    main = next((info["name"] for info in context["files"] if info["role"] == "main"), None)
    for entry in context["information"]:
        if entry["at"]["file"] != main or entry["at"]["sheet"].casefold() not in {"unit", "test"}:
            continue
        key = entry["key"].casefold()
        endpoint = {"start time": "first record Date", "end time": "last record Date"}.get(key)
        if endpoint is None or endpoint not in record_endpoints:
            continue
        at = dict(entry["at"])
        if len(entry["value_columns"]) == 1:
            at["column"] = entry["value_columns"][0]
        comparison = _clock_comparison(
            endpoint,
            record_endpoints[endpoint],
            f"{at['sheet']} {entry['key']}",
            (entry["value"], at),
            "workbook_endpoint_and_sample",
        )
        if comparison is not None:
            landmarks.append(comparison)

    for table in context["tables"]:
        role = table["role"]
        if (
            role == "instrument_steps"
            and first_step_at is not None
            and "first record Date" in record_endpoints
        ):
            column = _column(table, _ONSET_COLUMNS)
            if (
                column is None
                or table["file"] != first_step_at["file"]
                or table["sheet"] != first_step_at["sheet"]
            ):
                continue
            row = next((row for row in table["rows"] if row["row"] == first_step_at["row"]), None)
            if row is not None:
                at = {**first_step_at, "column": table["column_numbers"][column]}
                comparison = _clock_comparison(
                    "first record Date",
                    record_endpoints["first record Date"],
                    "first step onset",
                    (row["values"][column], at),
                    "matched_step_start",
                )
                if comparison is not None:
                    offsets.append(comparison)
        elif role == "events" and record_clock is not None:
            column = _column(table, _EVENT_TIME_COLUMNS)
            id_column = _column(table, _EVENT_RECORD_COLUMNS)
            event_column = _column(table, ("event",))
            if column is None or id_column is None or event_column is None:
                continue
            for row in table["rows"]:
                if str(row["values"][event_column]).strip().casefold() not in _SAMPLE_EVENTS:
                    continue
                number = _record_number(row["values"][id_column])
                reference = record_clock(number) if number is not None else None
                if reference is None:
                    continue
                at = {
                    "file": table["file"],
                    "sheet": table["sheet"],
                    "row": row["row"],
                    "column": table["column_numbers"][column],
                }
                comparison = _clock_comparison(
                    f"record {number} Date",
                    reference,
                    "first matched log sample",
                    (row["values"][column], at),
                    "matched_record_id",
                )
                if comparison is not None:
                    offsets.append(comparison)
                    break
    return landmarks, offsets


def _same_table(left: dict[str, Any], right: dict[str, Any]) -> bool:
    keys = ("sheet", "title", "header_row", "columns", "column_numbers", "row_count")
    return (
        not left["truncated"]
        and not right["truncated"]
        and all(left[k] == right[k] for k in keys)
        and json.dumps(left["rows"], ensure_ascii=False) == json.dumps(right["rows"], ensure_ascii=False)
    )


def read_neware_source_context(
    workbooks: list[tuple[Path, list[str], str]],
    *,
    skip_sheet: Any,
    record_endpoints: dict[str, ClockReference],
    first_step_at: dict[str, Any] | None = None,
    record_clock: Callable[[int], ClockReference | None] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """The information sheets of a test's workbooks as one ``source_context`` envelope, and warnings.

    ``workbooks``: (path, sheet names, role) for the main workbook and each continuation, in order.
    ``skip_sheet``: a predicate for the sheets the adapter reads as data (record sheets).
    """
    warnings: list[str] = []
    files: list[dict[str, Any]] = []
    information: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    unread_sheets: list[dict[str, str]] = []
    labels = workbook_labels([path for path, _, _ in workbooks])
    for path, sheet_names, role in workbooks:
        name = labels[path]
        files.append({"name": name, "sha256": _sha256(path), "role": role, "sheets": list(sheet_names)})
        for sheet in sheet_names:
            if skip_sheet(sheet):
                continue
            try:
                parsed = parse_information_sheet(name, sheet, _sheet_rows(path, sheet))
            except Exception as exc:  # an unreadable sheet is reported, not fatal
                warnings.append(f"NEWARE sheet {sheet!r} of {name} could not be read: {exc}")
                unread_sheets.append({"file": name, "sheet": sheet, "reason": str(exc)})
                continue
            for entry in parsed["entries"]:
                candidates = [
                    e
                    for e in information
                    if e["at"]["sheet"] == entry["at"]["sheet"]
                    and e["key"] == entry["key"]
                    and e.get("group") == entry.get("group")
                    and e["at"]["file"] != name
                ]
                value = json.dumps([entry["value"], entry.get("source_key")], ensure_ascii=False)
                same = next(
                    (
                        e
                        for e in candidates
                        if json.dumps([e["value"], e.get("source_key")], ensure_ascii=False) == value
                    ),
                    None,
                )
                if same is not None:
                    locator = {**entry["at"], "value_columns": entry["value_columns"]}
                    if "key_at" in entry:
                        locator["key_at"] = entry["key_at"]
                    same.setdefault("also_in", []).append(locator)
                    continue
                if candidates:
                    other = candidates[0]
                    warnings.append(
                        f"NEWARE {sheet} {entry['key']!r} differs between {other['at']['file']} "
                        f"({other['value']!r}) and {name} ({entry['value']!r}); both kept."
                    )
                information.append(entry)
            for table in parsed["tables"]:
                table["role"] = _role(sheet, table)
                twin = next(
                    (t for t in tables if t["file"] != name and _same_table(t, table)),
                    None,
                )
                if twin is not None:
                    twin.setdefault("also_in", []).append(name)
                else:
                    tables.append(table)
            notes += parsed["notes"]

    context: dict[str, Any] = {
        "version": SOURCE_CONTEXT_VERSION,
        "files": files,
        "information": information,
        "tables": tables,
        "notes": notes,
    }
    if unread_sheets:
        context["unread_sheets"] = unread_sheets
    landmarks, offsets = _clock_evidence(context, record_endpoints, first_step_at, record_clock)
    context["clock_landmark_differences"] = landmarks
    context["clock_offsets"] = offsets
    for item in offsets:
        if abs(item["seconds"]) >= CLOCK_OFFSET_WARNING_S:
            warnings.append(
                f"NEWARE clocks differ: {item['compared'][1]} is {item['seconds']:+.0f} s from the "
                f"{item['compared'][0]}; times are kept as recorded."
            )
    return context, warnings
