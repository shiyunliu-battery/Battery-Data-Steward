"""Keep what a NEWARE record-layout export says outside its record sheets.

A NEWARE test exported to Excel is one main workbook that holds every sheet (``unit``, ``test``,
``cycle``, ``step``, ``record``, ``log``, ...) and, when the records do not fit, continuation
workbooks that hold only ``record`` sheets. The adapter joins the record sheets into one table. This
module reads the other sheets of every workbook of the test and returns them as written: key/value
cells, the programmed step plan, the instrument's step and cycle summaries and its event log. Each
value keeps the file, sheet and row it came from. Nothing is interpreted: a nominal capacity written
as "-" stays "-", and a plan row is not turned into a mode or set point.

It also compares the clocks the sheets give for the start of the test (the first record's Date, the
unit and test start times, the first step onset, the first logged event) and reports any offset. It
changes no time.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import math
import re
from collections import Counter
from contextlib import suppress
from itertools import pairwise
from pathlib import Path
from typing import Any

# the source_context envelope; consumers read this, not NEWARE sheet names
SOURCE_CONTEXT_VERSION = "bds-source-context/0.1"
MAX_TABLE_ROWS = 100_000  # rows kept per table; row_count gives the full length
WIDE_ROW = 7  # a row with this many filled cells starts a table, never a key/value row
CLOCK_OFFSET_WARNING_S = 60.0  # offsets at or above this are reported as a warning

_TABLE_ROLES = {"step": "instrument_steps", "cycle": "instrument_cycles", "log": "events", "idle": "idle"}
_ONSET_COLUMNS = ("oneset date", "onset date", "start date", "start time")
_EVENT_TIME_COLUMNS = ("time", "date", "date time")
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
    text = str(value).strip()
    return text or None


def _filled(row: tuple) -> list[tuple[int, Any]]:
    return [(i, _plain(v)) for i, v in enumerate(row) if _plain(v) is not None]


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and not _NUMBER.match(value)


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
    import pandas as pd

    frame = pd.read_excel(path, sheet_name=sheet, header=None)
    return [tuple(None if pd.isna(v) else v for v in row) for row in frame.itertuples(index=False)]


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
    header_index: int,
    header: list[tuple[int, Any]],
    body: list[tuple[int, tuple]],
) -> dict[str, Any]:
    columns = [str(v) for _, v in header]
    positions = [i for i, _ in header]
    rows = [
        {"row": index + 1, "values": [_plain(row[j]) if j < len(row) else None for j in positions]}
        for index, row in body
    ]
    return {
        "file": file,
        "sheet": sheet,
        "title": title,
        "header_row": header_index + 1,
        "columns": columns,
        "row_count": len(rows),
        "truncated": len(rows) > MAX_TABLE_ROWS,
        "rows": rows[:MAX_TABLE_ROWS],
    }


def parse_information_sheet(file: str, sheet: str, rows: list[tuple]) -> dict[str, list[dict[str, Any]]]:
    """Key/value entries, tables and single-cell notes of one sheet, each with the row it came from.

    A sheet whose first filled row has four or more text cells is one table (``step``, ``cycle``,
    ``log``). In other sheets a row with seven or more filled cells starts an embedded table (the step
    plan) that runs to the next row with fewer than two filled cells; a one-row embedded table gives
    key/value entries (the channel units of ``unit``). Other rows are key/value pairs: the key columns
    are those of the rows that pair cleanly (an even number of filled cells, text in every key
    position), since these grids use merged cells. A row is read in those columns only when each key
    is followed by at most one value; otherwise (or when its first cell is not in a key column, or a
    key cell holds a number) it is one key followed by its value(s), as in ``device | 55 | 1 | 5``.
    """
    entries: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    filled_rows = [(i, _filled(r)) for i, r in enumerate(rows)]
    first = next(((i, f) for i, f in filled_rows if f), None)
    if first is None:
        return {"entries": entries, "tables": tables, "notes": notes}

    def at(index: int) -> dict[str, Any]:
        return {"file": file, "sheet": sheet, "row": index + 1}

    i0, f0 = first
    if len(f0) >= 4 and all(_is_text(v) for _, v in f0):
        body = [(i, rows[i]) for i, f in filled_rows if i > i0 and f]
        tables.append(_table(file, sheet, None, i0, f0, body))
        return {"entries": entries, "tables": tables, "notes": notes}

    votes: Counter[tuple[int, ...]] = Counter()
    for _, filled in filled_rows:
        if 4 <= len(filled) < WIDE_ROW and len(filled) % 2 == 0 and all(_is_text(v) for _, v in filled[0::2]):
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
            title = str(filled[0][1])
            notes.append({"text": title, "at": at(i)})
            i += 1
            continue
        if len(filled) >= WIDE_ROW:
            k = i + 1
            while k < len(rows) and len(filled_rows[k][1]) > 1:
                k += 1
            body = [(j, rows[j]) for j in range(i + 1, k)]
            if len(body) == 1:
                values = dict(_filled(rows[i + 1]))
                for column, name in filled:
                    entries.append(
                        {"key": str(name), "value": values.get(column), "at": at(i + 1), "group": title}
                    )
            else:
                tables.append(_table(file, sheet, title, i, filled, body))
            title = None
            i = k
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
                value = next((v for c, v in filled if column < c < end), None)
                entries.append({"key": str(key), "value": value, "at": at(i)})
        else:
            key, rest = filled[0][1], [v for _, v in filled[1:]]
            entries.append({"key": str(key), "value": rest[0] if len(rest) == 1 else rest, "at": at(i)})
        title = None
        i += 1
    return {"entries": entries, "tables": tables, "notes": notes}


def _role(sheet: str, table: dict[str, Any]) -> str:
    clean = sheet.strip().lower()
    if clean in _TABLE_ROLES:
        return _TABLE_ROLES[clean]
    columns = {c.strip().lower() for c in table["columns"]}
    if clean == "test" and {"step index", "step name"} <= columns:
        return "programme"
    return "other"


def _first_datetime(value: Any) -> dt.datetime | None:
    if not isinstance(value, str):
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y/%m/%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return dt.datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
    return None


def _column(table: dict[str, Any], names: tuple[str, ...]) -> int | None:
    lowered = [c.strip().lower() for c in table["columns"]]
    return next((lowered.index(n) for n in names if n in lowered), None)


def _clock_offsets(
    context: dict[str, Any],
    first_record: dt.datetime | None,
    last_record: dt.datetime | None,
    record_at: dict[str, Any],
) -> list[dict[str, Any]]:
    """Each other sheet's clock for the start (or end) of the test, minus the record sheet's."""
    if first_record is None:
        return []
    found: list[dict[str, Any]] = []

    def add(
        what: str, when: dt.datetime | None, at: dict[str, Any], reference: dt.datetime | None, ref_name: str
    ) -> None:
        if when is None or reference is None:
            return
        found.append(
            {
                "compared": [ref_name, what],
                "seconds": (when - reference).total_seconds(),
                "at": [record_at.get(ref_name), at],
            }
        )

    for entry in context["information"]:
        key = entry["key"].strip().lower()
        sheet = entry["at"]["sheet"]
        if key == "start time":
            add(
                f"{sheet} Start time",
                _first_datetime(entry["value"]),
                entry["at"],
                first_record,
                "first record Date",
            )
        elif key == "end time":
            add(
                f"{sheet} End time",
                _first_datetime(entry["value"]),
                entry["at"],
                last_record,
                "last record Date",
            )
    for table in context["tables"]:
        if not table["rows"]:
            continue
        if table["role"] == "instrument_steps":
            column = _column(table, _ONSET_COLUMNS)
            name = "first step onset"
        elif table["role"] == "events":
            column = _column(table, _EVENT_TIME_COLUMNS)
            name = "first logged event"
        else:
            continue
        if column is None:
            continue
        row = table["rows"][0]
        at = {"file": table["file"], "sheet": table["sheet"], "row": row["row"]}
        add(name, _first_datetime(row["values"][column]), at, first_record, "first record Date")
    return found


def read_neware_source_context(
    workbooks: list[tuple[Path, list[str], str]],
    *,
    skip_sheet: Any,
    first_record_date: Any = None,
    last_record_date: Any = None,
    record_date_at: dict[str, Any] | None = None,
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
    for path, sheet_names, role in workbooks:
        name = path.name
        files.append(
            {
                "name": name,
                "path": str(path),
                "sha256": _sha256(path),
                "role": role,
                "sheets": list(sheet_names),
            }
        )
        for sheet in sheet_names:
            if skip_sheet(sheet):
                continue
            try:
                parsed = parse_information_sheet(name, str(sheet), _sheet_rows(path, sheet))
            except Exception as exc:  # an unreadable sheet is reported, not fatal
                warnings.append(f"NEWARE sheet {sheet!r} of {name} could not be read: {exc}")
                continue
            for entry in parsed["entries"]:
                same = next(
                    (
                        e
                        for e in information
                        if e["at"]["sheet"] == entry["at"]["sheet"]
                        and e["key"] == entry["key"]
                        and e.get("group") == entry.get("group")
                        and e["at"]["file"] != name
                    ),
                    None,
                )
                if same is not None and same["value"] == entry["value"]:
                    same.setdefault("also_in", []).append(entry["at"])
                    continue
                if same is not None:
                    warnings.append(
                        f"NEWARE {entry['at']['sheet']} {entry['key']!r} differs between {same['at']['file']} "
                        f"({same['value']!r}) and {name} ({entry['value']!r}); both kept."
                    )
                information.append(entry)
            for table in parsed["tables"]:
                table["role"] = _role(str(sheet), table)
                twin = next(
                    (
                        t
                        for t in tables
                        if t["sheet"] == table["sheet"]
                        and t["title"] == table["title"]
                        and t["columns"] == table["columns"]
                        and [r["values"] for r in t["rows"]] == [r["values"] for r in table["rows"]]
                    ),
                    None,
                )
                if twin is not None:
                    twin.setdefault("also_in", []).append(name)
                    continue
                tables.append(table)
            notes += parsed["notes"]

    context: dict[str, Any] = {
        "version": SOURCE_CONTEXT_VERSION,
        "files": files,
        "information": information,
        "tables": tables,
        "notes": notes,
    }
    first = (
        first_record_date
        if isinstance(first_record_date, dt.datetime)
        else _first_datetime(_plain(first_record_date))
    )
    last = (
        last_record_date
        if isinstance(last_record_date, dt.datetime)
        else _first_datetime(_plain(last_record_date))
    )
    offsets = _clock_offsets(context, first, last, record_date_at or {})
    context["clock_offsets"] = offsets
    for item in offsets:
        if abs(item["seconds"]) >= CLOCK_OFFSET_WARNING_S:
            warnings.append(
                f"NEWARE clocks differ: {item['compared'][1]} is {item['seconds']:+.0f} s from the "
                f"{item['compared'][0]}; times are kept as recorded."
            )
    return context, warnings
