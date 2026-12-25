"""Digatron BTS-600 CSV exports: an information block, a column row and a units row, then the records.

Checked against the Warwick LG M50 exports in Battery Data Commons (bdc_000198, bdc_000025). Columns are read
only with the units those exports state; any other unit stops the read so that a profile can map it.
"""

from __future__ import annotations

import csv
import math
from itertools import pairwise
from pathlib import Path
from typing import Any

import polars as pl

from ..exceptions import InconsistentSourceError, UnsupportedFormatError
from ..io import DIGATRON_COLUMN_ROW_START, read_table_with_metadata
from ..reports import ColumnProvenance, DetectionResult
from .base import AdapterResult
from .generic import GenericAdapter

# Unit cells of the checked exports. `[T1]` names the temperature channel, not a unit.
_CHECKED_UNITS = {
    "Step Time": "ss.xxx",
    "Prog Time": "ss.xxx",
    "Voltage": "V",
    "Current": "A",
    "AhAccu": "Ah",
    "WhAccu": "Wh",
    "Watt": "Watt",
    "LogTemp001": "T1",
}
_STATUS = {"CHA": "charge", "DCH": "discharge", "PAU": "rest", "STO": "stop", "...": "start"}
_CONTEXT_COLUMNS = {
    "Status": "Digatron Status",
    "Cycle Level": "Digatron Cycle Level",
    "AhAccu": "Digatron AhAccu",
    "AhPrev": "Digatron AhPrev",
    "WhAccu": "Digatron WhAccu",
}
# Agreement required between a step's change in AhAccu or WhAccu and the integral of current or power
# over the same records (trapezoid rule), absolute or relative, whichever is larger.
_COUNTER_TOLERANCE = {"capacity": (0.005, 0.02), "energy": (0.02, 0.02)}


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in next(csv.reader([line]), [])]


def _column_row(cells: list[str]) -> bool:
    return tuple(cells[: len(DIGATRON_COLUMN_ROW_START)]) == DIGATRON_COLUMN_ROW_START


def _floats(series: pl.Series) -> list[float | None]:
    values = series.cast(pl.Float64, strict=False).to_list()
    return [None if value is None or not math.isfinite(value) else float(value) for value in values]


def _check_step_counters(
    points: dict[int, list[tuple[float, float, float]]], *, absolute: float, relative: float
) -> tuple[int, int, float]:
    """Compare each step's change in a counter with the trapezoid integral of its rate (per hour)."""
    compared = over = 0
    worst = 0.0
    for step_points in points.values():
        if len(step_points) < 2:
            continue
        integral = sum(
            0.5 * (rate + previous_rate) * (time - previous_time) / 3600
            for (previous_time, previous_rate, _), (time, rate, _) in pairwise(step_points)
        )
        difference = abs((step_points[-1][2] - step_points[0][2]) - integral)
        compared += 1
        worst = max(worst, difference)
        if difference > max(absolute, relative * abs(integral)):
            over += 1
    return compared, over, worst


class DigatronAdapter(GenericAdapter):
    id = "digatron"
    display_name = "Digatron"
    support_tier = "fixture-backed"
    evidence_tier = "public-fixture-backed"
    extensions = (".csv",)
    raw_current_sign = "charge-positive"
    column_aliases = {
        "test_time_s": ("Prog Time",),
        "step_time_s": ("Step Time",),
        "step_index": ("Step",),
        "cycle_index": ("Cycle",),
        "voltage_v": ("Voltage",),
        "current_a": ("Current",),
        "power_w": ("Watt",),
        "temperature_t1_deg_c": ("LogTemp001",),
    }

    def sniff(self, path: Path, sample: str) -> DetectionResult:
        if path.suffix.lower() not in self.extensions:
            return DetectionResult(self.id, 0.0, "not a CSV file")
        lines = sample.splitlines()[:60]
        for index, line in enumerate(lines):
            if not _column_row(_cells(line)):
                continue
            if any(previous.startswith("Measurement ID,") for previous in lines[:index]):
                return DetectionResult(self.id, 0.95, "Digatron information block and column row")
            units = _cells(lines[index + 1]) if index + 1 < len(lines) else []
            if len(units) >= 4 and all(cell.startswith("[") and cell.endswith("]") for cell in units[2:4]):
                return DetectionResult(self.id, 0.9, "Digatron column and units rows")
        if any(line.startswith("Measurement ID;") for line in lines) and any(
            {"SetFreq", "ActFreq", "Zreal1", "Zimg1"} <= set(line.split(";")) for line in lines
        ):
            return DetectionResult(self.id, 0.95, "Digatron information block and EIS column row")
        return DetectionResult(self.id, 0.0, "Digatron header with units or information block not found")

    def read_raw_with_metadata(self, path: Path, options: dict[str, Any] | None = None) -> AdapterResult:
        table = read_table_with_metadata(path, options=options)
        header_row = table.metadata.get("header_row")
        encoding = table.metadata.get("encoding") or "utf-8"
        if not isinstance(header_row, int):
            raise UnsupportedFormatError(f"{path.name}: no Digatron column row was found.")
        with path.open(encoding=encoding, errors="replace", newline="") as handle:
            head = [handle.readline() for _ in range(header_row + 2)]
        columns = _cells(head[header_row])
        if not _column_row(columns):
            raise UnsupportedFormatError(
                f"{path.name}: expected a Digatron column row starting {', '.join(DIGATRON_COLUMN_ROW_START)}."
            )
        unit_cells = _cells(head[header_row + 1]) if len(head) > header_row + 1 else []
        units = {
            name: (unit_cells[index].strip("[]") if index < len(unit_cells) else "")
            for index, name in enumerate(columns)
            if name
        }
        for name, expected in _CHECKED_UNITS.items():
            unit = units.get(name)
            if unit is not None and unit != expected and (name, unit) != ("Watt", "W"):
                # Authoritative: another reader would take the column at face value in a different unit.
                raise InconsistentSourceError(
                    f"{path.name}: Digatron column {name!r} states the unit [{units[name]}]; this reader was "
                    f"checked with [{expected}] only. Verify the units and use an explicit manual mapping."
                )

        information = []
        for row_number, line in enumerate(head[:header_row], start=1):
            cells = _cells(line)
            if cells and cells[0]:
                value = next((cell for cell in cells[1:] if cell), "")
                information.append(
                    {"key": cells[0], "value": value, "at": {"file": path.name, "row": row_number}}
                )

        data = table.data
        warnings = []
        # Only the zero-valued programme-start marker is metadata.
        start_records = []
        marker_values = ("Step Time", "Prog Time", "Voltage", "Current")
        if data.height and {"Status", *marker_values} <= set(data.columns):
            first = data.row(0, named=True)
            if str(first["Status"]).strip() == "..." and all(
                data[field].head(1).cast(pl.Float64, strict=False).item() == 0 for field in marker_values
            ):
                start_records = [{name: value for name, value in first.items() if value not in (None, "")}]
                data = data.slice(1)
                warnings.append(
                    "Set aside the Digatron programme-start record with zero placeholders; it is kept "
                    "in metadata['source_context']."
                )
        unnamed: list[dict[str, Any]] = []
        locator = "Prog Time" if "Prog Time" in data.columns else None
        for position, (header, name) in enumerate(zip(columns, data.columns, strict=False), start=1):
            if header:
                continue
            filled = data.filter(
                pl.col(name).is_not_null() & (pl.col(name).cast(pl.Utf8).str.strip_chars() != "")
            )
            if filled.height == 0:
                continue
            sample = filled.head(5)
            times = sample[locator].to_list() if locator else [None] * sample.height
            steps = sample["Step"].to_list() if "Step" in sample.columns else [None] * sample.height
            examples = [
                {"prog_time_s": time, "step": step, "value": value}
                for time, step, value in zip(
                    times, steps, sample.to_series(position - 1).to_list(), strict=True
                )
            ]
            unnamed.append({"field": position, "rows_with_values": filled.height, "examples": examples})
        if unnamed:
            fields = ", ".join(str(item["field"]) for item in unnamed)
            total = sum(item["rows_with_values"] for item in unnamed)
            warnings.append(
                f"Digatron field(s) {fields} have no column name but hold {total} value(s); they were not "
                "interpreted and are listed in metadata['digatron']['unnamed_columns']."
            )

        metadata = dict(table.metadata)
        metadata["source_context"] = {
            "information": information,
            "units": units,
            "programme_start_records": start_records,
            "source_file": path.name,
            "layout": "Digatron CSV export: information block, column row, units row, records",
        }
        metadata["digatron"] = {"unnamed_columns": unnamed}
        return AdapterResult(data, warnings=warnings, metadata=metadata)

    def process(self, path: Path, **kwargs: Any) -> AdapterResult:
        result = super().process(path, **kwargs)
        digatron = result.metadata.setdefault("digatron", {})
        for key, label in (
            ("_digatron_counter_checks", "counter_checks"),
            ("_digatron_sign_check", "current_sign_check"),
        ):
            value = result.metadata.pop(key, None)
            if value is not None:
                digatron[label] = value
        return result

    def normalize(
        self,
        raw: pl.DataFrame,
        *,
        profile: dict[str, Any] | None = None,
        strict: bool = True,
        keep_raw: bool = False,
        current_sign: str = "charge-positive",
        repair_policy: str = "warn",
    ) -> AdapterResult:
        # The export's current is signed, charge positive (checked per file against CHA/DCH below). Keep each
        # measured value and apply only the requested convention, instead of re-signing rows by status.
        declared = (profile or {}).get("raw_current_sign")
        signed_profile = (
            profile if declared else {**(profile or {}), "raw_current_sign": self.raw_current_sign}
        )
        result = super().normalize(
            raw,
            profile=signed_profile,
            strict=strict,
            keep_raw=keep_raw,
            current_sign=current_sign,
            repair_policy=repair_policy,
        )
        if not declared:
            self._label_export_sign(result)
        if result.data.is_empty():
            return result
        self._check_sign_against_status(raw, result)
        if "temperature_t1_deg_c" in result.data.columns and "LogTemp001" in raw.columns:
            result.warnings.append(
                "Digatron LogTemp001 states no unit (its unit cell names the channel T1); it was read as degrees "
                "Celsius."
            )
        self._derive_step_counters(raw, result, profile=profile)
        self._append_context_columns(raw, result)
        return result

    @staticmethod
    def _label_export_sign(result: AdapterResult) -> None:
        for item in result.provenance:
            if item.column == "current_a" and item.source == "profile.raw_current_sign":
                item.source = "Current"
                item.transform = (
                    (item.transform or "")
                    .replace("using the profile declaration", "")
                    .replace(
                        "declared as charge-positive in the profile",
                        "kept as exported (Digatron: charge positive)",
                    )
                    .strip()
                )
        normalization = result.metadata.get("current_sign_normalization")
        if isinstance(normalization, dict) and normalization.get("evidence") == "profile.raw_current_sign":
            normalization["evidence"] = "Digatron export convention: signed current, charge positive"

    @staticmethod
    def _check_sign_against_status(raw: pl.DataFrame, result: AdapterResult) -> None:
        """Count CHA records with negative current and DCH records with positive current beyond 1 mA."""
        if "Status" not in raw.columns or "Current" not in raw.columns:
            return
        noise = 0.001
        statuses = [str(value).strip() if value is not None else "" for value in raw["Status"].to_list()]
        current = _floats(raw["Current"])
        checked = contrary = 0
        for status, value in zip(statuses, current, strict=True):
            if value is None or status not in {"CHA", "DCH"} or abs(value) <= noise:
                continue
            checked += 1
            if (status == "CHA") != (value > 0):
                contrary += 1
        result.metadata.setdefault("_digatron_sign_check", {}).update(
            {"checked_rows": checked, "contrary_rows": contrary, "noise_a": noise}
        )
        if contrary:
            result.warnings.append(
                f"Digatron current: {contrary} of {checked} CHA/DCH record(s) above 1 mA have the opposite sign to "
                "their status. See the recorded conversion convention for the output current."
            )

    @staticmethod
    def _derive_step_counters(
        raw: pl.DataFrame, result: AdapterResult, *, profile: dict[str, Any] | None
    ) -> None:
        """Directional capacity and energy for each step from the running counters AhAccu and WhAccu.

        AhAccu and WhAccu run across steps with charge positive and can be reset by the test programme. Within a
        step, their change from the step's first valued record is the charge or discharge throughput of that
        step; the result is a step-reset accumulator. Each step's change is checked against the integral of
        current (or voltage times current) over the same records.
        """
        df = result.data
        needed = {"Status", "Step", "Step Time", "Current"}
        if not needed <= set(raw.columns) or "test_time_s" not in df.columns:
            return
        if (profile or {}).get("accumulator_reset_scope") not in {None, "step", "unknown"}:
            return
        statuses = [_STATUS.get(str(value).strip()) if value is not None else None for value in raw["Status"]]
        steps = raw["Step"].to_list()
        cycles = raw["Cycle"].to_list() if "Cycle" in raw.columns else [None] * raw.height
        step_times = _floats(raw["Step Time"])
        segment = []
        current_segment = 0
        for index in range(raw.height):
            if index:
                now, before = step_times[index], step_times[index - 1]
                restarted = now is not None and before is not None and now < before
                if restarted or steps[index] != steps[index - 1] or cycles[index] != cycles[index - 1]:
                    current_segment += 1
            segment.append(current_segment)
        times = _floats(df["test_time_s"])
        # The counters use the source sign, independent of the requested output convention.
        current = _floats(raw["Current"])
        voltage = _floats(raw["Voltage"]) if "Voltage" in raw.columns else [None] * raw.height
        checks: dict[str, Any] = {}
        derived = False
        for kind, source, unit in (("capacity", "AhAccu", "ah"), ("energy", "WhAccu", "wh")):
            labels = (f"charge_{kind}_{unit}", f"discharge_{kind}_{unit}")
            if source not in raw.columns or any(label in df.columns for label in labels):
                continue
            counter = _floats(raw[source])
            rate = (
                current
                if kind == "capacity"
                else [
                    None if v is None or i is None else v * i for v, i in zip(voltage, current, strict=True)
                ]
            )
            charge: list[float | None] = [None] * raw.height
            discharge: list[float | None] = [None] * raw.height
            base: dict[int, float] = {}
            contrary = 0
            contrary_segments: set[tuple[int, str]] = set()
            absolute, relative = _COUNTER_TOLERANCE[kind]
            for index, value in enumerate(counter):
                if value is None:
                    continue
                start = base.setdefault(segment[index], value)
                change = value - start
                status = statuses[index]
                if change == 0:
                    charge[index] = discharge[index] = 0.0
                elif status == "charge" and change > -absolute:
                    charge[index] = max(change, 0.0)
                elif status == "discharge" and change < absolute:
                    discharge[index] = max(-change, 0.0)
                elif status in {"charge", "discharge"}:
                    contrary += 1
                    contrary_segments.add((segment[index], status))
            if contrary_segments:
                for index, status in enumerate(statuses):
                    if status is not None and (segment[index], status) in contrary_segments:
                        charge[index] = discharge[index] = None
            # Each step's change in the counter against the integral of current or power over its records.
            points: dict[int, list[tuple[float, float, float]]] = {}
            for index, value in enumerate(counter):
                time, flow = times[index], rate[index]
                if value is not None and time is not None and flow is not None:
                    points.setdefault(segment[index], []).append((time, flow, value))
            compared, over, worst = _check_step_counters(points, absolute=absolute, relative=relative)
            checks[kind] = {
                "source": source,
                "steps_compared": compared,
                "max_abs_difference": worst,
                "steps_over_tolerance": over,
                "tolerance": {"absolute": absolute, "relative": relative},
                "contrary_rows": contrary,
            }
            for label, values in zip(labels, (charge, discharge), strict=True):
                df = df.with_columns(pl.Series(label, values, dtype=pl.Float64))
                direction = "CHA" if label.startswith("charge") else "DCH"
                result.provenance.append(
                    ColumnProvenance(
                        label,
                        f"{source}|Status|Step|Cycle|Step Time",
                        source_unit="Ah" if kind == "capacity" else "Wh",
                        transform=(
                            f"change in the Digatron running counter {source} since the first valued record "
                            f"of each step, in {direction} records (step-reset accumulator)"
                        ),
                    )
                )
            derived = True
            if over:
                result.warnings.append(
                    f"Digatron {source}: in {over} of {compared} step(s) its change differs from the integral of "
                    f"{'current' if kind == 'capacity' else 'voltage times current'} by more than the tolerance; "
                    f"see metadata['digatron']['counter_checks']."
                )
            if contrary:
                result.warnings.append(
                    f"Digatron {source}: {contrary} record(s) change against their CHA/DCH status; their "
                    "directional segments were left empty."
                )
        if not derived:
            return
        result.data = df
        # Merged into metadata["digatron"] by process(), after the reader's metadata is added.
        result.metadata["_digatron_counter_checks"] = checks
        result.metadata["accumulator_reset_scope"] = "step"

    @staticmethod
    def _append_context_columns(raw: pl.DataFrame, result: AdapterResult) -> None:
        df = result.data
        appended = []
        for source, label in _CONTEXT_COLUMNS.items():
            if source not in raw.columns or label in df.columns:
                continue
            values = raw[source] if source in {"Status"} else raw[source].cast(pl.Float64, strict=False)
            df = df.with_columns(values.alias(label))
            result.provenance.append(
                ColumnProvenance(label, source, transform="preserved Digatron source column")
            )
            appended.append(source)
        if not appended:
            return
        result.data = df
        mapped = set(result.metadata.get("mapped_columns", []))
        mapped.update(appended)
        result.metadata["mapped_columns"] = sorted(mapped)
        result.metadata["unmapped_columns"] = [
            column for column in result.metadata.get("unmapped_columns", []) if column not in set(appended)
        ]
