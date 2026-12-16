"""NEWARE adapter, including flat exports and multi-section files."""

from __future__ import annotations

import csv
import re
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from itertools import pairwise
from math import isfinite
from pathlib import Path
from typing import Any

import polars as pl

from ..exceptions import UnsupportedFormatError
from ..io import read_table, read_table_with_metadata, read_text, xlsx_sheet_names
from ..reports import ColumnProvenance, DetectionResult
from ..schema import SOURCE_TIME_TIE
from .base import AdapterResult
from .generic import GenericAdapter
from .neware_capacity import capacity_quanta, check_step_capacity, xls_capacity_quanta
from .neware_clocks import RecordClock, reconcile_record_clocks
from .neware_context import ClockReference, read_neware_source_context, workbook_labels

_STEP_TYPE_COLUMNS = ("Step Type", "Status", "Step Name", "状态")
_RECORD_TIME_COLUMN = "Record Time(h:min:s.ms)"
_DETAIL_RELATIVE_TIME = "相对时间(h:min:s.ms)"
_DETAIL_ABSOLUTE_TIME = "绝对时间"


class NewareAdapter(GenericAdapter):
    id = "neware"
    display_name = "NEWARE"
    adapter_version = "1"
    support_tier = "fixture-backed"
    evidence_tier = "public-fixture-backed"
    raw_current_sign = "charge-positive"
    signatures = (
        "neware",
        "cycle id",
        "step id",
        "record id",
        "voltage(v)",
        "current(ma)",
        "capacitance_dchg",
        "dcir(o)",
        "chg.capacity",
        "dchg.capacity",
        "datapoint",
        "total time",
        "step type",
        "channel voltage",
        "channel current",
        "电压(v)",
        "循环号",
        "工步号",
        "工步类型",
    )
    column_aliases = {
        "test_time_s": (
            "BDS test_time_s",
            "Total Time(s)",
            "Test Time(s)",
            "TotalTime(s)",
            "TotalTime_S",
            "Absolute Time(h:min:s.ms)",
            "Absolute Time (h:min:s.ms)",
            "Total Time",
            "Test Time",
            "总时间(s)",
            "测试时间(s)",
        ),
        "step_time_s": (
            "Time",
            "Time(h:min:s.ms)",
            "Time(s)",
            "Step Time",
            "State Time(s)",
            "Relative Time(s)",
            "Relative Time",
            "Relative Time(h:min:s.ms)",
            "Relative Time (h:min:s.ms)",
            _RECORD_TIME_COLUMN,
            "StepTime(s)",
            "Step Time(s)",
            "时间(s)",
            _DETAIL_RELATIVE_TIME,
        ),
        "voltage_v": ("Voltage(V)", "Voltage (V)", "Vol(V)", "Voltage", "Channel Voltage", "电压(V)"),
        "current_a": (
            "Current(mA)",
            "Current (mA)",
            "Cur(mA)",
            "Cur (mA)",
            "Cur(A)",
            "Cur (A)",
            "Cur[A]",
            "Curr(A)",
            "Curr (A)",
            "Current(A)",
            "Current (A)",
            "Current",
            "Channel Current",
            "电流(A)",
            "电流(mA)",
        ),
        "cycle_index": ("Cycle ID", "Cycle", "Cycle Index", "循环号", "循环"),
        "step_index": ("Step ID", "Step", "Step Index", "工步号", "步次"),
        "record_index": (
            "DataPoint",
            "Data Point",
            "Record ID",
            "Record",
            "Record Index",
            "Data serial number",
            "Record Number",
            "记录序号",
        ),
        "date_time": (
            "Realtime",
            "DateTime",
            "Datetime",
            "Absolute Time",
            "Date",
            "Date(h:min:s.ms)",
            "记录时间",
            _DETAIL_ABSOLUTE_TIME,
        ),
        "ambient_temperature_deg_c": (
            "Temperature(C)",
            "Temperature(°C)",
            "Temperature 1 (degC)",
            "温度(°C)",
        ),
        "charge_capacity_ah": (
            "Capacitance_Chg(mAh)",
            "Charge Capacity(mAh)",
            "Charge_Capacity(mAh)",
            "Charge_Capacity (mAh)",
            "Chg.Capacity(mAh)",
            "Chg. Capacity(mAh)",
            "充电容量(mAh)",
        ),
        "discharge_capacity_ah": (
            "Capacitance_DChg(mAh)",
            "Discharge Capacity(mAh)",
            "Discharge_Capacity(mAh)",
            "Discharge_Capacity (mAh)",
            "DChg.Capacity(mAh)",
            "DChg. Capacity(mAh)",
            "放电容量(mAh)",
        ),
        "charge_energy_wh": ("Engy_Chg(mWh)", "Charge Energy(mWh)", "充电能量(mWh)"),
        "discharge_energy_wh": ("Engy_DChg(mWh)", "Discharge Energy(mWh)", "放电能量(mWh)"),
        "power_w": ("Power(mW)",),
        "status": ("Step Name",),
        "internal_resistance_ohm": ("DCIR(O)", "DCIR(Ω)"),
    }

    def sniff(self, path: Path, sample: str) -> DetectionResult:
        lower = sample.lower()
        hits = [token for token in self.signatures if token.lower() in lower]
        if self._looks_like_neware_excel(path, sample):
            confidence = 0.92
            reason = "NEWARE Excel workbook detail or record sheets"
        elif self._looks_multisection(sample):
            confidence = 0.9
            reason = "NEWARE multi-section structure"
        elif hits:
            generic_hits = {"voltage(v)", "current(ma)"}
            specific_count = sum(hit.lower() not in generic_hits for hit in hits)
            generic_count = len(hits) - specific_count
            confidence = 0.05 + min(0.75, specific_count * 0.22 + generic_count * 0.06)
            hit_keys = {hit.lower() for hit in hits}
            if {"voltage(v)", "current(ma)"}.issubset(hit_keys):
                confidence = max(confidence, 0.45)
            reason = f"NEWARE signature hits: {', '.join(hits[:5])}"
        else:
            confidence = 0.0
            reason = "no NEWARE signature"
        return DetectionResult(self.id, confidence, reason)

    def read_raw(self, path: Path, options: dict[str, Any] | None = None) -> pl.DataFrame:
        if path.suffix.lower() not in {".xls", ".xlsx"}:
            text, _encoding = read_text(path)
            if self._looks_multisection(text):
                return self._read_multisection(text)
        excel_result = self._read_neware_excel_with_metadata(path, options)
        if excel_result is not None:
            return excel_result.data
        return read_table(path, options=options)

    def read_raw_with_metadata(self, path: Path, options: dict[str, Any] | None = None) -> AdapterResult:
        if path.suffix.lower() not in {".xls", ".xlsx"}:
            text, encoding = read_text(path)
            if self._looks_multisection(text):
                data = self._read_multisection(text)
                return AdapterResult(
                    data,
                    metadata={
                        "source_format": path.suffix.lower().lstrip(".") or "text",
                        "encoding": encoding,
                        "delimiter": ",",
                        "header_row": 2,
                        "neware_layout": "multi-section",
                        "raw_rows": data.height,
                        "raw_columns": list(data.columns),
                    },
                )
        excel_result = self._read_neware_excel_with_metadata(path, options)
        if excel_result is not None:
            return excel_result
        result = read_table_with_metadata(path, options=options)
        return AdapterResult(result.data, metadata=result.metadata)

    def process(self, path: Path, **kwargs: Any) -> AdapterResult:
        result = super().process(path, **kwargs)
        derived_clocks = result.metadata.get("derived_clock_columns", {})
        for item in result.provenance:
            clock = derived_clocks.get(item.source)
            if clock is not None:
                item.source = "|".join(clock["source_columns"])
                item.source_unit = None
                if item.transform and item.transform != "preserved NEWARE context":
                    item.transform = f"{clock['transform']}, then {item.transform}"
                else:
                    item.transform = clock["transform"]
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
        result = super().normalize(
            raw,
            profile=profile,
            strict=strict,
            keep_raw=keep_raw,
            current_sign=current_sign,
            repair_policy=repair_policy,
        )
        result = self._derive_detail_capacity_energy(raw, result)
        result = self._append_detail_auxiliary_columns(raw, result)
        result = self._append_record_context_columns(raw, result)
        return self._order_output_columns(result)

    @staticmethod
    def _looks_multisection(text: str) -> bool:
        lines = [line for line in text.splitlines()[:50] if line.strip()]
        if len(lines) < 4:
            return False
        return any(line.startswith(",,") for line in lines[3:]) and any(
            "record" in line.lower() for line in lines[:5]
        )

    @staticmethod
    def _looks_like_neware_excel(path: Path, sample: str) -> bool:
        if path.suffix.lower() not in {".xls", ".xlsx"}:
            return False
        sheet_names = _excel_sheet_names(path)
        if _neware_detail_sheets(sheet_names) or _neware_record_sheets(sheet_names):
            return True
        lower = sample.lower()
        has_neware_sheets = "detail_" in lower and ("statis_" in lower or "cycle_" in lower)
        has_detail_columns = all(token in lower for token in ("record index", "cur(a)", "voltage(v)"))
        has_record_sheet = "\nrecord\n" in f"\n{lower}\n" or "\nrecord\t" in f"\n{lower}"
        has_record_columns = all(
            token in lower for token in ("datapoint", "total time", "current(a)", "voltage(v)")
        )
        return has_neware_sheets or has_detail_columns or (has_record_sheet and has_record_columns)

    @staticmethod
    def _read_neware_excel_with_metadata(
        path: Path,
        options: dict[str, Any] | None,
    ) -> AdapterResult | None:
        if path.suffix.lower() not in {".xls", ".xlsx"}:
            return None
        options = dict(options or {})

        try:
            import pandas as pd

            if path.suffix.lower() == ".xlsx":
                workbook = None
                sheet_names = xlsx_sheet_names(path)
            else:
                workbook = pd.ExcelFile(path)
                sheet_names = [str(name) for name in workbook.sheet_names]
        except Exception:
            return None

        record_paths = _coerce_record_paths(options.get("neware_record_paths"))
        requested_sheet = options.get("sheet")
        if requested_sheet is not None:
            requested = str(requested_sheet)
            if _is_neware_record_sheet(requested):
                return _read_neware_record_workbook(
                    path,
                    sheet_names,
                    [requested],
                    pd,
                    selection="explicit-record-sheet",
                    record_paths=record_paths,
                )
            if not _is_neware_detail_sheet(requested):
                return None
            detail_sheets = [requested]
            selection = "explicit-detail-sheet"
        else:
            detail_sheets = _neware_detail_sheets(sheet_names)
            if not detail_sheets:
                record_sheets = _neware_record_sheets(sheet_names)
                if record_sheets:
                    return _read_neware_record_workbook(
                        path,
                        sheet_names,
                        record_sheets,
                        pd,
                        selection="neware-record-sheet"
                        if len(record_sheets) == 1
                        else "neware-split-record-sheets",
                        record_paths=record_paths,
                    )
            selection = "neware-detail-sheet" if len(detail_sheets) == 1 else "neware-split-detail-sheets"
        if not detail_sheets:
            aux_sheets = _neware_auxiliary_sheets(sheet_names)
            if aux_sheets:
                names = ", ".join(aux_sheets)
                raise UnsupportedFormatError(
                    f"NEWARE Excel file {path} only contains auxiliary sheets ({names}); "
                    "convert the primary workbook that contains Detail sheets."
                )
            return None

        missing = [sheet for sheet in detail_sheets if sheet not in sheet_names]
        if missing:
            raise UnsupportedFormatError(
                f"NEWARE Excel file {path} does not contain requested Detail sheet(s): {missing}."
            )

        detail_sheets = _sort_neware_detail_sheets(detail_sheets)
        if workbook is None:
            workbook = pd.ExcelFile(path)
        raw, metadata, warnings = _read_neware_detail_workbook(path, workbook, detail_sheets, pd)
        metadata.update(
            {
                "source_format": path.suffix.lower().lstrip("."),
                "backend": "pandas",
                "sheet_names": sheet_names,
                "selected_sheets": detail_sheets,
                "sheet_name": detail_sheets[0] if len(detail_sheets) == 1 else None,
                "neware_layout": "excel-detail-sheet"
                if len(detail_sheets) == 1
                else "excel-split-detail-sheets",
                "sheet_selection": selection,
                "raw_rows": raw.height,
                "raw_columns": list(raw.columns),
            }
        )
        return AdapterResult(raw, warnings=warnings, metadata=metadata)

    @staticmethod
    def _derive_detail_capacity_energy(raw: pl.DataFrame, result: AdapterResult) -> AdapterResult:
        status_source = _first_existing(raw.columns, ("Status", "Step Type", "Step Name"))
        if status_source is None:
            return result
        df = result.data
        if df.is_empty():
            return result

        status_values = [_classify_neware_status(value) for value in raw[status_source].to_list()]
        derived: list[str] = []

        capacity_col = _first_existing(
            raw.columns,
            ("CapaCity(Ah)", "Capacity(Ah)", "Capacity (Ah)", "Capacity"),
        )
        if capacity_col is not None:
            values = _float_values(raw[capacity_col])
            if "charge_capacity_ah" not in df.columns:
                df = df.with_columns(
                    pl.Series("charge_capacity_ah", _values_for_status(values, status_values, "charge"))
                )
                result.provenance.append(
                    ColumnProvenance(
                        "charge_capacity_ah",
                        f"{capacity_col}|{status_source}",
                        source_unit="Ah",
                        transform="split NEWARE detail capacity by charge status",
                    )
                )
                derived.append(capacity_col)
            if "discharge_capacity_ah" not in df.columns:
                df = df.with_columns(
                    pl.Series(
                        "discharge_capacity_ah",
                        _values_for_status(values, status_values, "discharge"),
                    )
                )
                result.provenance.append(
                    ColumnProvenance(
                        "discharge_capacity_ah",
                        f"{capacity_col}|{status_source}",
                        source_unit="Ah",
                        transform="split NEWARE detail capacity by discharge status",
                    )
                )
                derived.append(capacity_col)

        energy_col = _first_existing(raw.columns, ("Energy(Wh)", "Energy (Wh)", "Energy"))
        if energy_col is not None:
            values = _float_values(raw[energy_col])
            if "charge_energy_wh" not in df.columns:
                df = df.with_columns(
                    pl.Series("charge_energy_wh", _values_for_status(values, status_values, "charge"))
                )
                result.provenance.append(
                    ColumnProvenance(
                        "charge_energy_wh",
                        f"{energy_col}|{status_source}",
                        source_unit="Wh",
                        transform="split NEWARE detail energy by charge status",
                    )
                )
                derived.append(energy_col)
            if "discharge_energy_wh" not in df.columns:
                df = df.with_columns(
                    pl.Series("discharge_energy_wh", _values_for_status(values, status_values, "discharge"))
                )
                result.provenance.append(
                    ColumnProvenance(
                        "discharge_energy_wh",
                        f"{energy_col}|{status_source}",
                        source_unit="Wh",
                        transform="split NEWARE detail energy by discharge status",
                    )
                )
                derived.append(energy_col)

        if not derived:
            return result
        result.data = df
        mapped = set(result.metadata.get("mapped_columns", []))
        mapped.update(derived)
        result.metadata["mapped_columns"] = sorted(mapped)
        unmapped = [col for col in result.metadata.get("unmapped_columns", []) if col not in set(derived)]
        result.metadata["unmapped_columns"] = unmapped
        return result

    @staticmethod
    def _append_detail_auxiliary_columns(raw: pl.DataFrame, result: AdapterResult) -> AdapterResult:
        df = result.data
        if df.is_empty():
            return result

        appended: list[str] = []
        for col in raw.columns:
            if not _is_standard_auxiliary_column(col) or col in df.columns:
                continue
            values = _float_values(raw[col])
            df = df.with_columns(pl.Series(col, values, dtype=pl.Float64))
            result.provenance.append(
                ColumnProvenance(col, col, transform="merged NEWARE auxiliary detail channel")
            )
            appended.append(col)

            if _is_tu1_temperature_column(col) and "temperature_t1_deg_c" not in df.columns:
                df = df.with_columns(pl.Series("temperature_t1_deg_c", values, dtype=pl.Float64))
                result.provenance.append(
                    ColumnProvenance(
                        "temperature_t1_deg_c",
                        col,
                        source_unit="degC",
                        transform="copied from NEWARE auxiliary TU1 temperature channel",
                    )
                )
                appended.append("temperature_t1_deg_c")

        if not appended:
            return result
        result.data = df
        mapped = set(result.metadata.get("mapped_columns", []))
        mapped.update(appended)
        result.metadata["mapped_columns"] = sorted(mapped)
        unmapped = [col for col in result.metadata.get("unmapped_columns", []) if col not in set(appended)]
        result.metadata["unmapped_columns"] = unmapped
        return result

    @staticmethod
    def _append_record_context_columns(raw: pl.DataFrame, result: AdapterResult) -> AdapterResult:
        df = result.data
        if df.is_empty():
            return result

        context_columns = {
            "Step Type": "NEWARE Step Type",
            "NEWARE Step Type": "NEWARE Step Type",
            "Step Name": "NEWARE Step Type",
            "状态": "NEWARE Step Type",
            SOURCE_TIME_TIE: SOURCE_TIME_TIE,
            "Source Elapsed Time": "Source Elapsed Time",
            "Source Step Time": "Source Step Time",
            "Source Wall Time": "Source Wall Time",
        }
        appended: list[str] = []
        for source, label in context_columns.items():
            if source not in raw.columns or label in df.columns:
                continue
            df = df.with_columns(raw[source].alias(label))
            result.provenance.append(ColumnProvenance(label, source, transform="preserved NEWARE context"))
            appended.append(label)

        if not appended:
            return result
        result.data = df
        mapped = set(result.metadata.get("mapped_columns", []))
        mapped.update(source for source in context_columns if source in raw.columns)
        result.metadata["mapped_columns"] = sorted(mapped)
        unmapped = [
            col
            for col in result.metadata.get("unmapped_columns", [])
            if col not in set(context_columns) and col not in set(appended)
        ]
        result.metadata["unmapped_columns"] = unmapped
        return result

    @staticmethod
    def _order_output_columns(result: AdapterResult) -> AdapterResult:
        preferred = [
            "test_time_s",
            "date_time",
            "unix_time_s",
            "voltage_v",
            "current_a",
            "cycle_index",
            "step_index",
            "record_index",
            "step_time_s",
            "power_w",
            "ambient_temperature_deg_c",
            "temperature_t1_deg_c",
            "charge_capacity_ah",
            "discharge_capacity_ah",
            "charge_energy_wh",
            "discharge_energy_wh",
            "internal_resistance_ohm",
            "NEWARE Step Type",
        ]
        existing = [column for column in preferred if column in result.data.columns]
        existing.extend(column for column in result.data.columns if column not in set(existing))
        if existing != result.data.columns:
            result.data = result.data.select(existing)
        return result

    @staticmethod
    def _read_multisection(text: str) -> pl.DataFrame:
        lines = [line for line in text.splitlines() if line.strip()]
        cycle_header = _parse_csv_line(lines[0])
        step_header = _parse_csv_line(lines[1])
        record_header = _parse_csv_line(lines[2])

        cycle_col = _clean_cell(cycle_header[0]) if cycle_header else "Cycle ID"
        step_col = _clean_cell(step_header[1]) if len(step_header) > 1 else "Step ID"
        record_columns = [_clean_cell(c) for c in record_header]
        if record_columns:
            record_columns[0] = cycle_col or "Cycle ID"
        if len(record_columns) > 1:
            record_columns[1] = step_col or "Step ID"

        ir_index = None
        for idx, name in enumerate(step_header):
            if _clean_cell(name).lower() in {"dcir(o)", "dcir(ω)", "dcir(ohm)"}:
                ir_index = idx
                break
        if ir_index is not None and "DCIR(O)" not in record_columns:
            record_columns.append("DCIR(O)")

        rows: list[list[str | int | None]] = []
        cycle_number: str | int | None = None
        step_number: str | int | None = None
        ir_value: str | None = None
        for line in lines[3:]:
            cells = _parse_csv_line(line)
            if not cells:
                continue
            if line.startswith(',"') or (cells[0] == "" and len(cells) > 1 and cells[1] != ""):
                step_number = cells[1] if len(cells) > 1 else step_number
                if ir_index is not None and ir_index < len(cells):
                    ir_value = cells[ir_index]
                continue
            if line.startswith(",,") or (len(cells) > 2 and cells[0] == "" and cells[1] == ""):
                record = list(cells)
                if len(record) < len(record_columns):
                    record.extend([None] * (len(record_columns) - len(record)))
                record[0] = cycle_number
                if len(record) > 1:
                    record[1] = step_number
                if ir_index is not None:
                    if len(record) == len(record_columns) - 1:
                        record.append(ir_value)
                    else:
                        record[-1] = ir_value
                rows.append(record[: len(record_columns)])
                continue
            cycle_number = cells[0]

        return pl.DataFrame(rows, schema=record_columns, orient="row")


def _parse_csv_line(line: str) -> list[str]:
    return next(csv.reader([line]))


def _clean_cell(value: str) -> str:
    return str(value).replace("\t", "").replace('"', "").strip()


def _read_neware_detail_workbook(
    path: Path,
    workbook: Any,
    detail_sheets: list[str],
    pd: Any,
) -> tuple[pl.DataFrame, dict[str, Any], list[str]]:
    metadata: dict[str, Any] = {}
    warnings: list[str] = []
    frames = []
    for sheet in detail_sheets:
        frame = pd.read_excel(workbook, sheet_name=sheet).dropna(how="all")
        if not frame.empty:
            frames.append(frame)
    if not frames:
        raise UnsupportedFormatError(f"NEWARE Excel file {path} has no rows in Detail sheets.")

    combined = pd.concat(frames, ignore_index=True, sort=False)
    combined, order_metadata, order_warnings = _check_and_sort_detail_rows(combined, pd)
    warnings.extend(order_warnings)
    metadata.update(order_metadata)

    aux_tables, aux_metadata = _read_neware_auxiliary_tables(path, workbook, pd)
    metadata.update(aux_metadata)
    if aux_tables:
        combined = _merge_auxiliary_tables(combined, aux_tables, pd)

    if {_DETAIL_RELATIVE_TIME, _DETAIL_ABSOLUTE_TIME, "记录序号", "步次"}.issubset(combined.columns):
        metadata["source_columns"] = list(combined.columns)
        epoch = getattr(workbook.book, "epoch", None)
        if epoch is None and workbook.engine == "xlrd":
            epoch = datetime(1904, 1, 1) if workbook.book.datemode == 1 else datetime(1899, 12, 30)
        _set_record_clock(combined, [], pd, metadata, warnings, excel_epoch=epoch)

    return _pandas_to_polars_frame(combined, pd), metadata, warnings


def _read_neware_record_workbook(
    path: Path,
    sheet_names: list[str],
    record_sheets: list[str],
    pd: Any,
    *,
    selection: str,
    record_paths: list[Path] | None = None,
) -> AdapterResult:
    frames = []
    record_sheet_refs: list[str] = []
    record_sheet_sources: list[tuple[Path, str, list[str]]] = []
    record_path_refs: list[str] = []
    warnings: list[str] = []

    workbook_sources = (
        _explicit_neware_record_workbooks(path, sheet_names, record_paths)
        if record_paths
        else _neware_record_workbooks(path, sheet_names)
    )
    test_workbooks: list[tuple[Path, list[str], str]] = []
    for workbook_path, names in workbook_sources:
        selected = [sheet for sheet in record_sheets if sheet in names] if workbook_path == path else []
        if not selected:
            selected = _neware_record_sheets(names)
        test_workbooks.append(
            (workbook_path, list(names), "main" if workbook_path == path else "continuation")
        )
        for sheet in selected:
            frame = _read_excel_sheet_as_pandas(workbook_path, sheet, pd, worksheet_rows=True).dropna(
                how="all"
            )
            if frame.empty:
                continue
            record_sheet_sources.append((workbook_path, sheet, list(frame.columns)))
            frame["__bds_source_sheet"] = len(record_sheet_sources) - 1
            frame["__bds_source_row"] = frame.index
            frames.append(frame)
            record_sheet_refs.append(f"{workbook_path.name}:{sheet}")
        if selected:
            record_path_refs.append(str(workbook_path))

    if not frames:
        raise UnsupportedFormatError(f"NEWARE Excel file {path} has no rows in record sheets.")

    combined = pd.concat(frames, ignore_index=True, sort=False)
    combined, order_metadata, order_warnings = _check_and_sort_record_rows(combined, pd)
    warnings.extend(order_warnings)
    epochs = {part.attrs.get("neware_epoch") for part in frames}
    epoch = epochs.pop() if len(epochs) == 1 else None
    combined.attrs["neware_epoch"] = epoch

    metadata: dict[str, Any] = {
        "source_format": path.suffix.lower().lstrip("."),
        "backend": "openpyxl" if path.suffix.lower() == ".xlsx" else "pandas",
        "sheet_names": sheet_names,
        "selected_sheets": record_sheets,
        "sheet_name": record_sheets[0] if len(record_sheets) == 1 else None,
        "record_sheets": record_sheet_refs,
        "source_columns": list(
            dict.fromkeys(column for _, _, columns in record_sheet_sources for column in columns)
        ),
        "record_paths": record_path_refs,
        "record_continuation_paths": [item for item in record_path_refs if item != str(path)],
        "neware_layout": "excel-record-sheet",
        "sheet_selection": selection,
    }
    metadata.update(order_metadata)
    step_frame = _read_optional_neware_context_sheet(path, sheet_names, "step", pd)
    cycle_frame = _read_optional_neware_context_sheet(path, sheet_names, "cycle", pd)
    combined, context_metadata = _append_record_context_from_summaries(
        combined,
        step_frame=step_frame,
        cycle_frame=cycle_frame,
        pd=pd,
    )
    metadata.update(context_metadata)
    combined.attrs["neware_epoch"] = epoch  # the context join can drop frame attrs
    if context_metadata.get("step_context_alignment") == "refused":
        warnings.append(
            "NEWARE step sheet not joined: its row order, identifiers and record runs did not give a "
            "consistent assignment and a complete unambiguous date assignment could not be verified."
        )
    first_step_at = None
    step_time = _first_existing(combined.columns, NewareAdapter.column_aliases["step_time_s"])
    if (
        step_frame is not None
        and "__bds_step_row" in combined
        and combined["__bds_step_row"].iloc[0] == 0
        and step_time is not None
        and _duration_to_seconds(combined[step_time].iloc[0], epoch) == 0
    ):
        step_sheet = next(name for name in sheet_names if name.strip().casefold() == "step")
        main_label = workbook_labels([p for p, _, _ in test_workbooks])[path]
        first_step_at = {"file": main_label, "sheet": step_sheet, "row": int(step_frame.index[0])}
    metadata["source_context"], context_warnings = _record_workbook_source_context(
        combined, test_workbooks, record_sheet_sources, first_step_at, pd
    )
    warnings.extend(context_warnings)
    combined = combined.drop(columns=["__bds_source_sheet", "__bds_source_row"])

    record_id = _first_existing(combined.columns, NewareAdapter.column_aliases["record_index"])
    durations = _matched_step_durations(combined, step_frame, record_id)
    if durations:
        metadata["neware_step_durations"] = durations
        metadata["neware_step_duration_record_count"] = len(combined)
        if record_id:
            metadata["neware_step_duration_record_column"] = record_id
    clock = _set_record_clock(combined, durations, pd, metadata, warnings)
    # Each compared source must support the declared precision. General-format
    # inputs have no declared rounding allowance.
    quanta = [part.attrs.get("neware_quanta", {}) for part in frames]
    combined.attrs["neware_quanta"] = {
        column: min(values.get(column, 0.0) for values in quanta) for column in set().union(*quanta)
    }
    metadata["step_capacity_check"] = check_step_capacity(
        combined, step_frame, clock.seconds.tolist(), pd, resolution=clock.tick, warnings=warnings
    )
    metadata["step_capacity_check"]["time_column"] = clock.name
    combined = combined.drop(columns=["__bds_step_row"], errors="ignore")
    metadata.update({"raw_rows": len(combined), "raw_columns": [str(col) for col in combined.columns]})
    return AdapterResult(_pandas_to_polars_frame(combined, pd), warnings=warnings, metadata=metadata)


def _record_workbook_source_context(
    combined: Any,
    workbooks: list[tuple[Path, list[str], str]],
    record_sheet_sources: list[tuple[Path, str, list[str]]],
    first_step_at: dict[str, Any] | None,
    pd: Any,
) -> tuple[dict[str, Any], list[str]]:
    """Locate source Date cells in the workbooks after the record rows have been ordered."""
    date_col = _first_existing(combined.columns, NewareAdapter.column_aliases["date_time"])
    record_id = _first_existing(combined.columns, NewareAdapter.column_aliases["record_index"])
    endpoints: dict[str, ClockReference] = {}
    labels = workbook_labels([p for p, _, _ in workbooks])

    def clock_at(position: int) -> ClockReference | None:
        file, sheet, columns = record_sheet_sources[int(combined["__bds_source_sheet"].iloc[position])]
        if date_col is None or date_col not in columns:
            return None
        at = {
            "file": labels[file],
            "sheet": sheet,
            "row": int(combined["__bds_source_row"].iloc[position]),
            "column": columns.index(date_col) + 1,
        }
        if record_id is not None:
            at["record"] = str(combined[record_id].iloc[position])
        return combined[date_col].iloc[position], at

    for name, position in (("first record Date", 0), ("last record Date", -1)):
        if (reference := clock_at(position)) is not None:
            endpoints[name] = reference

    unique_positions: Any = None

    def record_clock(number: int) -> ClockReference | None:
        nonlocal unique_positions
        if record_id is None:
            return None
        if unique_positions is None:
            ids = pd.Index(pd.to_numeric(combined[record_id], errors="coerce"))
            unique = ~ids.duplicated(keep=False)
            unique_positions = pd.Series(range(len(ids)), index=ids).iloc[unique]
        position = unique_positions.get(number)
        return clock_at(int(position)) if position is not None else None

    return read_neware_source_context(
        workbooks,
        skip_sheet=_is_neware_record_sheet,
        record_endpoints=endpoints,
        first_step_at=first_step_at,
        record_clock=record_clock if date_col is not None and record_id is not None else None,
    )


def _coerce_record_paths(value: Any) -> list[Path] | None:
    if value is None:
        return None
    if isinstance(value, (str, Path)):
        return [Path(value)]
    try:
        return [Path(item) for item in value]
    except TypeError:
        return None


def _explicit_neware_record_workbooks(
    path: Path,
    sheet_names: list[str],
    record_paths: list[Path] | None,
):
    seen: set[Path] = set()
    for candidate in [path, *(record_paths or [])]:
        resolved = Path(candidate)
        if resolved in seen or not resolved.is_file():
            continue
        seen.add(resolved)
        names = sheet_names if resolved == path else _excel_sheet_names(resolved)
        if _neware_record_sheets(names):
            yield resolved, names


def _neware_record_workbooks(path: Path, sheet_names: list[str]):
    yield path, sheet_names
    if not any(_is_neware_context_sheet(name) for name in sheet_names):
        return
    for sibling in sorted(
        path.parent.glob(f"{path.stem}_*{path.suffix}"), key=lambda p: _natural_key(p.name)
    ):
        if sibling == path or not sibling.is_file():
            continue
        if not re.match(rf"^{re.escape(path.stem)}_\d+{re.escape(path.suffix)}$", sibling.name, re.I):
            continue
        names = _excel_sheet_names(sibling)
        if _neware_record_sheets(names):
            yield sibling, names


def _excel_sheet_names(path: Path) -> list[str]:
    if path.suffix.lower() == ".xlsx":
        try:
            return xlsx_sheet_names(path)
        except Exception:
            return []
    try:
        import pandas as pd

        return [str(name) for name in pd.ExcelFile(path).sheet_names]
    except Exception:
        return []


@dataclass(frozen=True)
class NewareRecordFileInfo:
    path: str
    source_format: str
    sheet_names: list[str]
    record_columns: list[str]
    row_count: int
    start_date: str | None
    end_date: str | None
    start_point: int | None
    end_point: int | None
    start_total_time_s: float | None
    end_total_time_s: float | None
    has_record: bool
    has_context: bool
    context_sheets: list[str]
    role: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "source_format": self.source_format,
            "sheet_names": self.sheet_names,
            "record_columns": self.record_columns,
            "row_count": self.row_count,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "start_point": self.start_point,
            "end_point": self.end_point,
            "start_total_time_s": self.start_total_time_s,
            "end_total_time_s": self.end_total_time_s,
            "has_record": self.has_record,
            "has_context": self.has_context,
            "context_sheets": self.context_sheets,
            "role": self.role,
        }


def inspect_neware_record_file(path: str | Path) -> dict[str, Any]:
    """Inspect a NEWARE record-style export without loading the full table into memory."""
    info = _inspect_neware_record_file(Path(path))
    return info.to_dict()


def group_neware_record_files(paths: list[str | Path]) -> list[dict[str, Any]]:
    """Group NEWARE record exports into tests using content ranges, not only filenames."""
    infos = [_inspect_neware_record_file(Path(path)) for path in paths]
    candidates = [info for info in infos if info.has_record and info.row_count > 0]
    candidates.sort(key=_neware_info_sort_key)

    groups: list[dict[str, Any]] = []
    for info in candidates:
        duplicate_group = _find_duplicate_group(groups, info)
        if duplicate_group is not None:
            _add_duplicate_or_replace(duplicate_group, info)
            continue

        continuation_group = _find_continuation_group(groups, info)
        if continuation_group is not None:
            continuation_group["segments"].append(info)
            continue

        groups.append({"segments": [info], "duplicates": []})

    return [_finalize_neware_group(index + 1, group) for index, group in enumerate(groups)]


def _inspect_neware_record_file(path: Path) -> NewareRecordFileInfo:
    suffix = path.suffix.lower()
    if suffix in {".xlsx", ".xls"}:
        return _inspect_neware_record_workbook(path)
    if suffix in {".csv", ".txt", ".tsv"}:
        return _inspect_neware_record_csv(path)
    return NewareRecordFileInfo(
        path=str(path),
        source_format=suffix.lstrip(".") or "unknown",
        sheet_names=[],
        record_columns=[],
        row_count=0,
        start_date=None,
        end_date=None,
        start_point=None,
        end_point=None,
        start_total_time_s=None,
        end_total_time_s=None,
        has_record=False,
        has_context=False,
        context_sheets=[],
        role="unsupported",
    )


def _inspect_neware_record_workbook(path: Path) -> NewareRecordFileInfo:
    sheet_names = _excel_sheet_names(path)
    record_sheets = _neware_record_sheets(sheet_names)
    context_sheets = [name for name in sheet_names if _is_neware_context_sheet(name)]
    if not record_sheets:
        return NewareRecordFileInfo(
            path=str(path),
            source_format=path.suffix.lower().lstrip("."),
            sheet_names=sheet_names,
            record_columns=[],
            row_count=0,
            start_date=None,
            end_date=None,
            start_point=None,
            end_point=None,
            start_total_time_s=None,
            end_total_time_s=None,
            has_record=False,
            has_context=bool(context_sheets),
            context_sheets=context_sheets,
            role="unsupported",
        )

    columns, row_count, first, last = _scan_xlsx_record_bounds(path, record_sheets[0])
    return _info_from_record_bounds(
        path=path,
        source_format=path.suffix.lower().lstrip("."),
        sheet_names=sheet_names,
        columns=columns,
        row_count=row_count,
        first=first,
        last=last,
        has_context=bool(context_sheets),
        context_sheets=context_sheets,
    )


def _inspect_neware_record_csv(path: Path) -> NewareRecordFileInfo:
    columns, row_count, first, last = _scan_csv_record_bounds(path)
    has_record = _looks_like_record_columns(columns)
    return _info_from_record_bounds(
        path=path,
        source_format=path.suffix.lower().lstrip(".") or "text",
        sheet_names=[],
        columns=columns if has_record else [],
        row_count=row_count if has_record else 0,
        first=first if has_record else None,
        last=last if has_record else None,
        has_context=False,
        context_sheets=[],
    )


def _scan_xlsx_record_bounds(
    path: Path, sheet: str
) -> tuple[list[str], int, dict[str, Any] | None, dict[str, Any] | None]:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        worksheet = workbook[sheet]
        with suppress(Exception):
            worksheet.reset_dimensions()
        header: list[str] | None = None
        row_count = 0
        first: dict[str, Any] | None = None
        last: dict[str, Any] | None = None
        for row in worksheet.iter_rows(values_only=True):
            if _is_empty_row(row):
                continue
            if header is None:
                header = _dedupe_columns(
                    [_clean_header_cell(value, index) for index, value in enumerate(row)]
                )
                continue
            values = list(row[: len(header)])
            if len(values) < len(header):
                values.extend([None] * (len(header) - len(values)))
            if _looks_like_repeated_header(values, header):
                continue
            record = dict(zip(header, values, strict=True))
            row_count += 1
            if first is None:
                first = record
            last = record
        return header or [], row_count, first, last
    finally:
        workbook.close()


def _scan_csv_record_bounds(
    path: Path,
) -> tuple[list[str], int, dict[str, Any] | None, dict[str, Any] | None]:
    sample = path.read_text(encoding="utf-8-sig", errors="replace")[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel

    row_count = 0
    first: dict[str, Any] | None = None
    last: dict[str, Any] | None = None
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
        reader = csv.DictReader(handle, dialect=dialect)
        columns = [str(column) for column in (reader.fieldnames or [])]
        for row in reader:
            if not any(str(value).strip() for value in row.values() if value is not None):
                continue
            row_count += 1
            if first is None:
                first = dict(row)
            last = dict(row)
    return columns, row_count, first, last


def _info_from_record_bounds(
    *,
    path: Path,
    source_format: str,
    sheet_names: list[str],
    columns: list[str],
    row_count: int,
    first: dict[str, Any] | None,
    last: dict[str, Any] | None,
    has_context: bool,
    context_sheets: list[str],
) -> NewareRecordFileInfo:
    date_col = _first_existing(columns, ("Date", "Absolute Time", "Realtime", "DateTime", "Datetime"))
    point_col = _first_existing(columns, ("DataPoint", "Data Point", "Record Index", "Record ID"))
    total_col = _first_existing(columns, ("Total Time", "Total Time(s)", "TotalTime(s)", "Test Time(s)"))
    has_record = _looks_like_record_columns(columns)
    role = "main" if has_context and has_record else "record-continuation" if has_record else "unsupported"
    return NewareRecordFileInfo(
        path=str(path),
        source_format=source_format,
        sheet_names=sheet_names,
        record_columns=columns,
        row_count=row_count,
        start_date=_clean_optional(first.get(date_col)) if first and date_col else None,
        end_date=_clean_optional(last.get(date_col)) if last and date_col else None,
        start_point=_parse_int(first.get(point_col)) if first and point_col else None,
        end_point=_parse_int(last.get(point_col)) if last and point_col else None,
        start_total_time_s=_duration_to_seconds(first.get(total_col)) if first and total_col else None,
        end_total_time_s=_duration_to_seconds(last.get(total_col)) if last and total_col else None,
        has_record=has_record,
        has_context=has_context,
        context_sheets=context_sheets,
        role=role,
    )


def _looks_like_record_columns(columns: list[str]) -> bool:
    slugs = {_slug(column) for column in columns}
    return (
        any(slug in {"datapoint", "recordindex", "recordid"} for slug in slugs)
        and any(slug in {"date", "absolutetime", "realtime", "datetime"} for slug in slugs)
        and any("voltage" in slug or slug in {"volv"} for slug in slugs)
        and any("current" in slug or slug.startswith("cur") for slug in slugs)
    )


def _neware_info_sort_key(info: NewareRecordFileInfo) -> tuple[datetime, int, str]:
    return (
        _parse_datetime_value(info.start_date) or datetime.max,
        info.start_point if info.start_point is not None else 2**63 - 1,
        info.path.lower(),
    )


def _find_duplicate_group(
    groups: list[dict[str, Any]],
    info: NewareRecordFileInfo,
) -> dict[str, Any] | None:
    for group in groups:
        if any(_neware_infos_duplicate(segment, info) for segment in group["segments"]):
            return group
    return None


def _find_continuation_group(
    groups: list[dict[str, Any]],
    info: NewareRecordFileInfo,
) -> dict[str, Any] | None:
    candidates = [
        group for group in groups if group["segments"] and _neware_info_continues(group["segments"][-1], info)
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda group: _neware_info_score(group["segments"][-1]))


def _add_duplicate_or_replace(group: dict[str, Any], info: NewareRecordFileInfo) -> None:
    for index, segment in enumerate(group["segments"]):
        if not _neware_infos_duplicate(segment, info):
            continue
        if _neware_info_score(info) > _neware_info_score(segment):
            group["duplicates"].append(segment)
            group["segments"][index] = info
        else:
            group["duplicates"].append(info)
        return
    group["duplicates"].append(info)


def _neware_infos_duplicate(left: NewareRecordFileInfo, right: NewareRecordFileInfo) -> bool:
    return (
        left.row_count == right.row_count
        and left.start_point == right.start_point
        and left.end_point == right.end_point
        and left.start_date == right.start_date
        and left.end_date == right.end_date
        and left.start_total_time_s == right.start_total_time_s
        and left.end_total_time_s == right.end_total_time_s
    )


def _neware_info_continues(previous: NewareRecordFileInfo, current: NewareRecordFileInfo) -> bool:
    if previous.end_point is not None and current.start_point is not None:
        if current.start_point != previous.end_point + 1:
            return False
    elif previous.end_total_time_s is not None and current.start_total_time_s is not None:
        if current.start_total_time_s < previous.end_total_time_s:
            return False
    else:
        return False

    previous_end = _parse_datetime_value(previous.end_date)
    current_start = _parse_datetime_value(current.start_date)
    if previous_end is not None and current_start is not None and current_start < previous_end:
        return False

    if previous.record_columns and current.record_columns:
        previous_required = {_slug(column) for column in previous.record_columns[:10]}
        current_required = {_slug(column) for column in current.record_columns[:10]}
        if previous_required != current_required:
            return False
    return True


def _neware_info_score(info: NewareRecordFileInfo) -> int:
    score = 0
    if info.source_format in {"xlsx", "xls"}:
        score += 10
    if info.has_context:
        score += 20
    if info.role == "main":
        score += 5
    return score


def _finalize_neware_group(index: int, group: dict[str, Any]) -> dict[str, Any]:
    segments: list[NewareRecordFileInfo] = sorted(group["segments"], key=_neware_info_sort_key)
    duplicates: list[NewareRecordFileInfo] = sorted(group["duplicates"], key=_neware_info_sort_key)
    primary = _select_primary_neware_segment(segments)
    return {
        "group_id": f"neware-test-{index:03d}",
        "primary_path": primary.path,
        "output_stem": Path(primary.path).stem,
        "record_paths": [segment.path for segment in segments],
        "duplicate_paths": [duplicate.path for duplicate in duplicates],
        "segments": [segment.to_dict() for segment in segments],
        "duplicates": [duplicate.to_dict() for duplicate in duplicates],
        "row_count": sum(segment.row_count for segment in segments),
        "start_date": segments[0].start_date if segments else None,
        "end_date": segments[-1].end_date if segments else None,
        "start_point": segments[0].start_point if segments else None,
        "end_point": segments[-1].end_point if segments else None,
        "has_context": any(segment.has_context for segment in segments),
        "order_checks": _neware_group_order_checks(segments),
    }


def _select_primary_neware_segment(segments: list[NewareRecordFileInfo]) -> NewareRecordFileInfo:
    return max(segments, key=_neware_info_score)


def _neware_group_order_checks(segments: list[NewareRecordFileInfo]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    for previous, current in pairwise(segments):
        previous_end = _parse_datetime_value(previous.end_date)
        current_start = _parse_datetime_value(current.start_date)
        date_order_ok = previous_end is None or current_start is None or current_start >= previous_end
        point_continuity_ok = (
            previous.end_point is not None
            and current.start_point is not None
            and current.start_point == previous.end_point + 1
        )
        total_time_order_ok = (
            previous.end_total_time_s is None
            or current.start_total_time_s is None
            or current.start_total_time_s >= previous.end_total_time_s
        )
        checks.append(
            {
                "previous_path": previous.path,
                "current_path": current.path,
                "date_order_ok": date_order_ok,
                "point_continuity_ok": point_continuity_ok,
                "total_time_order_ok": total_time_order_ok,
            }
        )
    return checks


def _read_optional_neware_context_sheet(
    path: Path,
    sheet_names: list[str],
    target: str,
    pd: Any,
) -> Any | None:
    sheet = next((name for name in sheet_names if str(name).strip().lower() == target), None)
    if sheet is None:
        return None
    frame = _read_excel_sheet_as_pandas(path, sheet, pd, worksheet_rows=True).dropna(how="all")
    return None if frame.empty else frame


def _read_excel_sheet_as_pandas(path: Path, sheet: str, pd: Any, *, worksheet_rows: bool = False) -> Any:
    if path.suffix.lower() != ".xlsx":
        frame = pd.read_excel(path, sheet_name=sheet)
        if worksheet_rows:
            frame.index = pd.RangeIndex(start=2, stop=len(frame) + 2)
        if (
            path.suffix.lower() == ".xls"
            and not frame.empty
            and (sheet.strip().lower() == "step" or _is_neware_record_sheet(sheet))
        ):
            frame.attrs["neware_quanta"] = xls_capacity_quanta(path, sheet, frame)
        return frame

    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        worksheet = workbook[sheet]
        with suppress(Exception):
            worksheet.reset_dimensions()
        rows = enumerate(worksheet.iter_rows(values_only=True), start=1)
        header: list[str] | None = None
        columns: dict[str, list[Any]] = {}
        for _, row in rows:
            if _is_empty_row(row):
                continue
            header = _dedupe_columns([_clean_header_cell(value, index) for index, value in enumerate(row)])
            columns = {name: [] for name in header}
            break
        if header is None:
            return pd.DataFrame()

        width = len(header)
        source_rows = []
        for row_number, row in rows:
            if _is_empty_row(row):
                continue
            values = list(row[:width])
            if len(values) < width:
                values.extend([None] * (width - len(values)))
            if _looks_like_repeated_header(values, header):
                continue
            for name, value in zip(header, values, strict=True):
                columns[name].append(value)
            if worksheet_rows:
                source_rows.append(row_number)
        frame = pd.DataFrame(columns, index=source_rows if worksheet_rows else None)
        epoch = getattr(workbook, "epoch", None)
        frame.attrs["neware_epoch"] = epoch if isinstance(epoch, datetime) else None
        if sheet.strip().lower() in {"step", "record"} or _is_neware_record_sheet(sheet):
            frame.attrs["neware_quanta"] = capacity_quanta(worksheet, header, frame)
        return frame
    finally:
        workbook.close()


def _is_empty_row(row: Any) -> bool:
    return not row or all(value is None or str(value).strip() == "" for value in row)


# a unit in parentheses written twice at the end of a header, as some NEWARE BTS exports do: Voltage(V)(V)
_REPEATED_UNIT = re.compile(r"(\([^()]+\))\s*\1$")


def _clean_header_cell(value: Any, index: int) -> str:
    text = "" if value is None else str(value).strip()
    text = _REPEATED_UNIT.sub(r"\1", text)
    return text or f"Column_{index + 1}"


def _dedupe_columns(columns: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    output: list[str] = []
    for column in columns:
        count = seen.get(column, 0)
        seen[column] = count + 1
        output.append(column if count == 0 else f"{column}_{count + 1}")
    return output


def _looks_like_repeated_header(values: list[Any], header: list[str]) -> bool:
    comparable = ["" if value is None else str(value).strip() for value in values]
    return comparable == header


def _check_and_sort_record_rows(frame: Any, pd: Any) -> tuple[Any, dict[str, Any], list[str]]:
    metadata: dict[str, Any] = {"time_order_checked": True}
    warnings: list[str] = []
    output = frame

    datapoint_col = _first_existing(output.columns, NewareAdapter.column_aliases["record_index"])
    if datapoint_col is not None:
        records = pd.to_numeric(output[datapoint_col], errors="coerce")
        record_order_ok = _series_non_decreasing(records)
        metadata["record_index_monotonic"] = record_order_ok
        if not record_order_ok:
            output = (
                output.assign(__bds_record_sort=records)
                .sort_values("__bds_record_sort", kind="mergesort")
                .drop(columns=["__bds_record_sort"])
                .reset_index(drop=True)
            )
            warnings.append(f"NEWARE record rows were sorted by {datapoint_col}.")

    return output, metadata, warnings


def _matched_step_durations(records: Any, steps: Any | None, record_id: str | None) -> list[dict[str, Any]]:
    if steps is None or "__bds_step_row" not in records:
        return []
    column = _first_existing(steps.columns, ("Step Time", "Time", "Step Time(s)", "Step Time(h:min:s.ms)"))
    if column is None:
        return []
    result = []
    for row, group in records.groupby("__bds_step_row", sort=False):
        duration = _duration_to_seconds(steps[column].iloc[int(row)], steps.attrs.get("neware_epoch"))
        if duration is not None and isfinite(duration) and duration >= 0:
            item = {
                "first_row": int(group.index[0]),
                "last_row": int(group.index[-1]),
                "duration_s": duration,
            }
            if record_id is not None:
                for key, idx in (("first_record", 0), ("last_record", -1)):
                    raw_id = group[record_id].iloc[idx]
                    try:
                        number = float(raw_id)
                    except (ValueError, TypeError):
                        continue
                    if number.is_integer():
                        item[key] = int(number)
            result.append(item)
    return result


def _clock_tick(seconds: Any, raw: Any = None) -> float:
    if raw is not None:
        # A field may explicitly encode milliseconds even if this particular run falls on whole seconds.
        fractions = raw.astype(str).str.extract(r":\d{2}\.(\d+)$", expand=False).dropna()
        if not fractions.empty:
            return 10.0 ** -int(fractions.str.len().max())
    # The finest fractional digit present bounds the encoded precision. Integer seconds can be rounded.
    valid = seconds.dropna()
    for digits in range(7):
        if ((valid - valid.round(digits)).abs() < 1e-8).all():
            return 10.0**-digits
    return 1e-9


def _record_span(frame: Any, first: int, last: int, record_id: str | None) -> dict[str, Any]:
    span = {"first_row": int(frame.index[first]), "last_row": int(frame.index[last])}
    if record_id is not None:
        return {
            **span,
            "first_record": str(frame[record_id].iloc[first]),
            "last_record": str(frame[record_id].iloc[last]),
        }
    return span


def _record_timing_evidence(
    frame: Any, wall: RecordClock, step: RecordClock, selected: RecordClock, runs: Any
) -> dict[str, Any]:
    """Describe timing evidence in the two-clock NEWARE record layout."""
    record_id = _first_existing(frame.columns, NewareAdapter.column_aliases["record_index"])
    limit = wall.tick + step.tick
    residual = wall.seconds - step.seconds
    wall_delta, step_delta = wall.seconds.diff(), step.seconds.diff()
    delta = wall_delta - step_delta
    # Report a wall tick lost or gained against an equal number of whole wall
    # ticks measured by Record Time, as well as changes beyond the rounding limit.
    whole_wall_ticks = ((step_delta / wall.tick).round() * wall.tick - step_delta).abs() <= 1e-8
    interval_disagrees = (delta.abs() > limit + 1e-8) | (
        (step_delta > 0) & whole_wall_ticks & (delta.abs() >= wall.tick - 1e-8)
    )

    def clock_span(first: int, last: int) -> dict[str, Any]:
        return {
            **_record_span(frame, first, last, record_id),
            "first_wall_time": str(frame[wall.name].iloc[first]),
            "last_wall_time": str(frame[wall.name].iloc[last]),
            "first_step_time": str(frame[step.name].iloc[first]),
            "last_step_time": str(frame[step.name].iloc[last]),
        }

    disagreements = []
    for occurrence, offsets in residual.groupby(runs, sort=False):
        low, high = offsets.idxmin(), offsets.idxmax()
        spread = float(offsets[high] - offsets[low])
        if spread <= limit + 1e-8:
            continue
        first, last = offsets.index[0], offsets.index[-1]
        a, b = sorted((low, high))
        changes = interval_disagrees.loc[offsets.index[1:]]
        disagreements.append(
            {
                **_record_span(frame, first, last, record_id),
                "step_occurrence": int(occurrence),
                "offset_span_s": spread,
                "offset_extrema": {
                    **clock_span(a, b),
                    "first_offset_s": float(offsets[a] - offsets[first]),
                    "last_offset_s": float(offsets[b] - offsets[first]),
                },
                "interval_disagreements": [
                    {
                        **clock_span(i - 1, i),
                        "wall_interval_s": float(wall_delta[i]),
                        "step_interval_s": float(step_delta[i]),
                        "wall_minus_step_s": float(delta[i]),
                    }
                    for i in changes.index[changes]
                ],
            }
        )
    return {
        "record_column": record_id,
        "wall_time_column": wall.name,
        "test_time_column": selected.name,
        "within_step_time_column": step.name,
        "within_step_agreement_limit_s": limit,
        "step_disagreements": disagreements,
        "unverified_step_boundaries": [
            {**clock_span(i - 1, i), "wall_interval_s": float(wall_delta[i])}
            for i in runs.index[runs.ne(runs.shift())][1:]
        ],
    }


def _set_record_clock(
    frame: Any,
    durations: list[dict[str, Any]],
    pd: Any,
    metadata: dict[str, Any],
    warnings: list[str],
    *,
    excel_epoch: datetime | None = None,
) -> RecordClock:
    elapsed_col = _first_existing(frame.columns, NewareAdapter.column_aliases["test_time_s"][1:])
    step_col = _first_existing(frame.columns, NewareAdapter.column_aliases["step_time_s"])
    date_col = _first_existing(frame.columns, NewareAdapter.column_aliases["date_time"])

    def duration_clock(column: str | None) -> RecordClock | None:
        if column is None:
            return None
        epoch = frame.attrs.get("neware_epoch")
        seconds = pd.to_numeric(
            frame[column].map(lambda cell: _duration_to_seconds(cell, epoch)), errors="coerce"
        ).astype(float)
        return RecordClock(column, seconds, _clock_tick(seconds, frame[column]))

    elapsed, step = duration_clock(elapsed_col), duration_clock(step_col)
    wall = None
    parsed_source = None
    if date_col is not None:
        values = frame[date_col]
        if excel_epoch is not None and pd.api.types.is_numeric_dtype(values):
            from xlrd.xldate import xldate_as_datetime

            datemode = int(excel_epoch.year == 1904)
            parsed_source = values.map(
                lambda value: xldate_as_datetime(value, datemode) if pd.notna(value) else pd.NaT
            )
            values = parsed_source
            metadata["neware_wall_time_encoding"] = {
                "type": "excel_serial_date",
                "epoch": excel_epoch.date().isoformat(),
            }
        dates = pd.to_datetime(values, errors="coerce", format="mixed")
        metadata["absolute_time_monotonic"] = _datetime_series_non_decreasing(dates)
        seconds = (dates - dates.iloc[0]).dt.total_seconds()
        wall = RecordClock(date_col, seconds, _clock_tick(seconds, frame[date_col]))
    boundaries = pd.Series(False, index=frame.index)
    step_identifiers = [
        _first_existing(frame.columns, aliases)
        for aliases in (
            ("__bds_step_row",),
            NewareAdapter.column_aliases["step_index"],
            ("Step Number",),
            _STEP_TYPE_COLUMNS,
        )
    ]
    cycle = _first_existing(frame.columns, NewareAdapter.column_aliases["cycle_index"])
    for name in [*step_identifiers, cycle]:
        if name:
            identity = frame[name]
            boundaries |= identity.notna() & identity.shift().notna() & identity.ne(identity.shift())
    boundaries.iloc[0] = True
    runs = boundaries.cumsum()
    by_run = {int(runs.iloc[item["first_row"]]): item["duration_s"] for item in durations}
    prefer_record_time = (
        step_col is not None
        and step_col == _first_existing(frame.columns, (_RECORD_TIME_COLUMN, _DETAIL_RELATIVE_TIME))
        and any(name is not None and frame[name].notna().all() for name in step_identifiers)
    )
    selected, clock_warnings, details = reconcile_record_clocks(
        elapsed, wall, step, boundaries, by_run, prefer_record_time=prefer_record_time
    )
    warnings.extend(clock_warnings)
    metadata["neware_clock_checks"] = details
    if elapsed:
        metadata["total_time_strictly_increasing"] = bool(
            elapsed.seconds.notna().all() and (elapsed.seconds.diff().iloc[1:] > 0).all()
        )
    analysis = selected
    clock_sources = [selected.name]
    clock_transform = "computed elapsed seconds from the selected NEWARE clock"
    if step is not None and selected.name == step.name and selected is not step:
        clock_transform = "reconstructed elapsed seconds from NEWARE step time and matched step durations"
    use_record_time = (
        wall is not None
        and step is not None
        and details[step.name].get("preferred_for_within_step_intervals")
    )
    if use_record_time and step is not None and wall is not None:
        step_delta = step.seconds.diff()
        wall_delta = wall.seconds.diff()
        useful_step = step_delta.where(~boundaries).groupby(runs).transform("max").gt(0)
        wall_span = wall.seconds.groupby(runs).transform("max") - wall.seconds.groupby(runs).transform("min")
        use_step = ~boundaries & (useful_step | wall_span.le(wall.tick + step.tick))
        analysis = RecordClock(
            "BDS test_time_s",
            step_delta.where(use_step, wall_delta).fillna(0).cumsum(),
            min(step.tick, wall.tick),
        )
        clock_sources = [step.name, wall.name]
        clock_transform = "combined elapsed intervals from the NEWARE step and wall clocks"
        timing = _record_timing_evidence(frame, wall, step, analysis, runs)
        timing["analysis_interval_sources"] = {"within_steps": step.name, "step_boundaries": wall.name}
        wall_fallback = ~boundaries & ~use_step
        record_id = _first_existing(frame.columns, NewareAdapter.column_aliases["record_index"])
        timing["wall_clock_fallback_steps"] = [
            _record_span(frame, group.index[0] - 1, group.index[-1], record_id)
            for _, group in runs[wall_fallback].groupby(runs, sort=False)
        ]
        metadata["neware_record_timing"] = timing
        warnings.append(
            f"NEWARE {step.name} provides finer timing within steps; {wall.name} provides observed boundary intervals."
        )
    tied = analysis.seconds.diff().eq(0)
    # The tie flag and the source clocks are kept for every record workbook, tied or not, so that
    # workbooks of one layout always export the same columns.
    frame[SOURCE_TIME_TIE] = tied
    derived_clocks = {
        SOURCE_TIME_TIE: {
            "source_columns": clock_sources,
            "transform": "compared consecutive NEWARE analysis timestamps for equality",
        },
    }
    for source, label in (
        (elapsed_col, "Source Elapsed Time"),
        (step_col, "Source Step Time"),
        (date_col, "Source Wall Time"),
    ):
        if source is not None:
            frame[label] = frame[source]
            derived_clocks[label] = {
                "source_columns": [source],
                "transform": "copied the recorded NEWARE clock",
            }
    if step is not None and _has_excel_duration_cells(frame[step.name]):
        # The copy above keeps the source cells; the mapped step time column carries the parsed seconds.
        frame[step.name] = step.seconds
    if parsed_source is not None and date_col is not None:
        frame[date_col] = parsed_source
    if tied.any():
        within = int((tied & ~boundaries).sum())
        record_id = _first_existing(frame.columns, NewareAdapter.column_aliases["record_index"])
        metadata["neware_timestamp_ties"] = {
            "within_step": within,
            "at_step_boundary": int(tied.sum()) - within,
            "clock_resolution_s": analysis.tick,
            "row_flag": SOURCE_TIME_TIE,
            "record_column": record_id,
            "pairs": [
                {
                    **_record_span(frame, i - 1, i, record_id),
                    "at_step_boundary": bool(boundaries.iloc[i]),
                    "elapsed_s": float(analysis.seconds.iloc[i]),
                }
                for i in range(1, len(tied))
                if tied.iloc[i]
            ],
        }
        warnings.append(
            f"NEWARE {analysis.name}: retained {int(tied.sum())} equal analysis timestamps in record order."
        )
    metadata.update(test_time_source=analysis.name, test_time_duplicate_timestamps_adjusted=False)
    # An elapsed column of Excel durations read as datetimes is not numeric: export the parsed seconds.
    elapsed_dates = elapsed_col is not None and _has_excel_duration_cells(frame[elapsed_col])
    if analysis is not elapsed or elapsed_dates:
        frame["BDS test_time_s"] = analysis.seconds
        derived_clocks["BDS test_time_s"] = {"source_columns": clock_sources, "transform": clock_transform}
    metadata["derived_clock_columns"] = derived_clocks
    if (
        step is not None
        and step.tick < selected.tick
        and details[selected.name]["within_step_ties"]
        and details[step.name].get("agrees_within_steps")
        and not details[step.name]["within_step_ties"]
    ):
        warnings.append(
            f"NEWARE {step.name} provides finer timing within steps for the capacity check. "
            f"The whole-test clock uses {selected.name}."
        )
        return step
    return step if step is not None and use_record_time else selected


def _append_record_context_from_summaries(
    frame: Any,
    *,
    step_frame: Any | None,
    cycle_frame: Any | None,
    pd: Any,
) -> tuple[Any, dict[str, Any]]:
    metadata: dict[str, Any] = {}
    output = frame
    if step_frame is not None:
        metadata["step_rows"] = len(step_frame)
        output, joined, how = _append_step_context(output, step_frame, pd)
        metadata["step_context_joined"] = joined
        metadata["step_context_alignment"] = how
    if cycle_frame is not None:
        metadata["cycle_rows"] = len(cycle_frame)
        output, joined = _append_cycle_context(output, cycle_frame, pd)
        metadata["cycle_context_joined"] = joined
    return output, metadata


def _append_step_context(frame: Any, step_frame: Any, pd: Any) -> tuple[Any, bool, str | None]:
    """The step sheet's cycle, step index, step number and step type on each record row, and how the rows were
    matched: "order" (_step_context_by_order), "date" (_step_context_by_date), or "refused" when neither gives a
    join whose step types agree with the record sheet's (the rows then carry no step context)."""
    date_col = _first_existing(frame.columns, ("Date", "Absolute Time", "Realtime", "DateTime", "Datetime"))
    start_col = _first_existing(
        step_frame.columns, ("Oneset Date", "Onset Date", "Start Date", "Start Time", "Absolute start time")
    )
    end_col = _first_existing(step_frame.columns, ("End Date", "End Time", "Absolute end time"))

    cycle_col = _first_existing(step_frame.columns, ("Cycle Index", "Cycle", "Cycle ID"))
    step_col = _first_existing(step_frame.columns, ("Step Index", "Step", "Step ID"))
    step_number_col = _first_existing(step_frame.columns, ("Step Number", "Step No.", "StepNo"))
    step_type_col = _first_existing(step_frame.columns, _STEP_TYPE_COLUMNS)

    if step_frame.empty:
        return frame, False, "refused"
    steps = step_frame.copy()
    steps["__bds_start"] = (
        pd.to_datetime(steps[start_col], errors="coerce", format="mixed") if start_col else pd.NaT
    )
    steps["__bds_end"] = (
        pd.to_datetime(steps[end_col], errors="coerce", format="mixed") if end_col else pd.NaT
    )
    keep = ["__bds_start", "__bds_end"]
    if cycle_col is not None:
        steps["__bds_cycle"] = pd.to_numeric(steps[cycle_col], errors="coerce")
        keep.append("__bds_cycle")
    if step_col is not None:
        steps["__bds_step"] = pd.to_numeric(steps[step_col], errors="coerce")
        keep.append("__bds_step")
    if step_number_col is not None:
        steps["__bds_step_number"] = pd.to_numeric(steps[step_number_col], errors="coerce")
        keep.append("__bds_step_number")
    if step_type_col is not None:
        steps["NEWARE Step Type"] = steps[step_type_col]
        keep.append("NEWARE Step Type")
    steps["__bds_step_row"] = range(len(steps))
    steps = steps[[*keep, "__bds_step_row"]].reset_index(drop=True)
    if "__bds_step_number" in steps.columns:
        numbers = steps["__bds_step_number"]
        if numbers.notna().all():
            # Some instruments restart the counter in each cycle.
            if numbers.is_unique or "__bds_cycle" not in steps:
                groups = [numbers]
            else:
                groups = [g for _, g in numbers.groupby(steps["__bds_cycle"], sort=False)]
            if any(not g.is_monotonic_increasing for g in groups):
                return frame, False, "refused"
    records = frame.copy()
    records["__bds_pos"] = range(len(records))
    how = "order"
    context = _step_context_by_order(records, steps, pd)
    if context is None:
        how = "date"
        context = _step_context_by_date(records, date_col, steps, pd)
    if context is None:
        return frame, False, "refused"
    for aliases, key in (
        (("Cycle Index", "Cycle ID", "Cycle"), "__bds_cycle"),
        (("Step Index", "Step ID", "Step"), "__bds_step"),
        (("Step Number", "Step No.", "StepNo"), "__bds_step_number"),
    ):
        own = _first_existing(records.columns, aliases)
        if own and key in context:
            values = pd.to_numeric(records[own], errors="coerce")
            other = context[key].reset_index(drop=True)
            if (values.notna() & other.notna() & (values != other)).any():
                return frame, False, "refused"
    records["__bds_step_row"] = context["__bds_step_row"].to_numpy()
    output = records
    if (
        cycle_col is not None
        and _first_existing(output.columns, ("Cycle Index", "Cycle ID", "Cycle")) is None
        and "__bds_cycle" in context.columns
    ):
        output = output.merge(
            context["__bds_cycle"].rename("Cycle Index"),
            left_on="__bds_pos",
            right_index=True,
            how="left",
        )
    if (
        step_col is not None
        and _first_existing(output.columns, ("Step Index", "Step ID", "Step")) is None
        and "__bds_step" in context.columns
    ):
        output = output.merge(
            context["__bds_step"].rename("Step Index"),
            left_on="__bds_pos",
            right_index=True,
            how="left",
        )
    if "Step Number" not in output.columns and "__bds_step_number" in context.columns:
        output = output.merge(
            context["__bds_step_number"].rename("Step Number"),
            left_on="__bds_pos",
            right_index=True,
            how="left",
        )
    for column in ("NEWARE Step Type",):
        if column in output.columns or column not in context.columns:
            continue
        output = output.merge(
            context[column].rename(column),
            left_on="__bds_pos",
            right_index=True,
            how="left",
        )
    return output.drop(columns=["__bds_pos"]), True, how


def _type_key(value: Any) -> str:
    """A step type compared without case, spaces or separators (CC DChg, CC_DChg)."""
    return re.sub(r"[^a-z0-9]+", "", str(value).lower())


def _step_context_by_order(records: Any, steps: Any, pd: Any) -> Any | None:
    """Each record row's step, matched by order: a run of records starts at the first row, wherever the record's step
    type changes, and wherever its time in step goes back. When the runs and the step rows (in worksheet order)
    are as many and have the same types, the k-th run is the k-th step. This uses no clock, so a step sheet whose
    dates are offset from the record sheet's (another time zone, daylight saving) still joins. None when the record
    sheet has no step type or time in step, or when the runs do not match the step rows."""
    type_col = _first_existing(records.columns, _STEP_TYPE_COLUMNS)
    time_col = _first_existing(records.columns, NewareAdapter.column_aliases["step_time_s"])
    if type_col is None or time_col is None or "NEWARE Step Type" not in steps.columns:
        return None
    epoch = records.attrs.get("neware_epoch")
    seconds = pd.to_numeric(
        records[time_col].map(lambda cell: _duration_to_seconds(cell, epoch)), errors="coerce"
    )
    if seconds.isna().any():
        return None
    types = records[type_col].map(_type_key)
    starts = (types != types.shift()) | (seconds < seconds.shift())
    for aliases in (("Cycle Index", "Cycle ID", "Cycle"), ("Step Index", "Step ID", "Step")):
        identity = _first_existing(records.columns, aliases)
        if identity is not None:
            values = records[identity]
            starts |= values.notna() & values.shift().notna() & values.ne(values.shift())
    starts.iloc[0] = True
    run = starts.cumsum() - 1
    run_types = types[starts.to_numpy()].tolist()
    if run_types != steps["NEWARE Step Type"].map(_type_key).tolist():
        return None
    if (steps["__bds_start"].diff().dropna() < pd.Timedelta(0)).any():
        # A repeated local hour is usable only if the record clock also rolls back at the same step.
        date_col = _first_existing(records.columns, ("Date", "Absolute Time", "Realtime", "DateTime"))
        if date_col is None:
            return None
        dates = pd.to_datetime(records.loc[starts, date_col], errors="coerce", format="mixed")
        if (
            dates.isna().any()
            or (dates.diff() < pd.Timedelta(0)).tolist()
            != (steps["__bds_start"].diff() < pd.Timedelta(0)).tolist()
        ):
            return None
    context = steps.iloc[run.to_numpy()].reset_index(drop=True)
    context.index = records["__bds_pos"].to_numpy()
    context.index.name = "__bds_pos"
    return context


def _step_context_by_date(records: Any, date_col: str | None, steps: Any, pd: Any) -> Any | None:
    """Each record row's step by wall clock: the step whose onset is the last before the record's date, within the
    step's end. Refused (None) when the record sheet's own step type disagrees with the step it is joined to: the
    sheets' clocks then differ, and a join would give each row another step's numbers."""
    if date_col is None or steps[["__bds_start", "__bds_end"]].isna().any().any():
        return None
    starts, ends = steps["__bds_start"], steps["__bds_end"]
    if not starts.is_monotonic_increasing or (ends < starts).any() or (starts < ends.shift()).any():
        return None
    dated = records.assign(__bds_date=pd.to_datetime(records[date_col], errors="coerce", format="mixed"))
    if dated["__bds_date"].isna().any() or not dated["__bds_date"].is_monotonic_increasing:
        return None
    # With inclusive intervals a sample at a shared endpoint has two possible owners.
    if dated["__bds_date"].isin(starts[starts == ends.shift()]).any():
        return None
    merged = pd.merge_asof(
        dated[["__bds_pos", "__bds_date"]],
        steps,
        left_on="__bds_date",
        right_on="__bds_start",
        direction="backward",
    )
    context = merged.set_index("__bds_pos")
    positions = context["__bds_step_row"]
    if (
        positions.isna().any()
        or not positions.is_monotonic_increasing
        or positions.nunique() != len(steps)
        or (context["__bds_date"] > context["__bds_end"]).any()
    ):
        return None
    type_col = _first_existing(records.columns, ("Step Type", "Status"))
    if type_col is not None and "NEWARE Step Type" in context.columns:
        joined = context["NEWARE Step Type"].dropna()
        own = records.set_index("__bds_pos")[type_col].reindex(joined.index)
        if (own.map(_type_key) != joined.map(_type_key)).any():
            return None
    return context


def _append_cycle_context(frame: Any, cycle_frame: Any, pd: Any) -> tuple[Any, bool]:
    record_cycle_col = _first_existing(frame.columns, ("Cycle Index", "Cycle", "Cycle ID"))
    cycle_col = _first_existing(cycle_frame.columns, ("Cycle Index", "Cycle", "Cycle ID"))
    if record_cycle_col is None or cycle_col is None:
        return frame, False
    record_cycles = pd.to_numeric(frame[record_cycle_col], errors="coerce").dropna()
    summary_cycles = pd.to_numeric(cycle_frame[cycle_col], errors="coerce").dropna()
    if record_cycles.empty or summary_cycles.empty:
        return frame, False
    return frame, bool(set(record_cycles.astype(int)).issubset(set(summary_cycles.astype(int))))


def _check_and_sort_detail_rows(frame: Any, pd: Any) -> tuple[Any, dict[str, Any], list[str]]:
    metadata: dict[str, Any] = {"time_order_checked": True}
    warnings: list[str] = []
    output = frame

    if "Record Index" in output.columns:
        records = pd.to_numeric(output["Record Index"], errors="coerce")
        record_order_ok = _series_non_decreasing(records)
        metadata["record_index_monotonic"] = record_order_ok
        if not record_order_ok:
            output = (
                output.assign(__bds_record_sort=records)
                .sort_values("__bds_record_sort", kind="mergesort")
                .drop(columns=["__bds_record_sort"])
                .reset_index(drop=True)
            )
            warnings.append("NEWARE Detail rows were sorted by Record Index.")

    if "Absolute Time" in output.columns:
        times = pd.to_datetime(output["Absolute Time"], errors="coerce")
        absolute_time_order_ok = _datetime_series_non_decreasing(times)
        metadata["absolute_time_monotonic"] = absolute_time_order_ok
        if not absolute_time_order_ok:
            warnings.append(
                "NEWARE Detail Absolute Time values are not monotonic after Record Index ordering."
            )

    return output, metadata, warnings


def _read_neware_auxiliary_tables(
    path: Path,
    workbook: Any,
    pd: Any,
) -> tuple[dict[str, list[Any]], dict[str, Any]]:
    tables: dict[str, list[Any]] = {}
    auxiliary_sheets: list[str] = []
    auxiliary_paths: list[str] = []

    for workbook_path, handle in _neware_auxiliary_workbooks(path, workbook, pd):
        used_this_workbook = False
        for sheet in _sort_neware_detail_sheets(
            _neware_auxiliary_sheets([str(s) for s in handle.sheet_names])
        ):
            sheet_frame = pd.read_excel(handle, sheet_name=sheet).dropna(how="all")
            if sheet_frame.empty:
                continue
            record_col = _find_record_id_column(sheet_frame.columns)
            if record_col is None:
                continue
            for value_col in _auxiliary_value_columns(sheet_frame.columns):
                label = _standard_auxiliary_column_name(value_col)
                table = sheet_frame[[record_col, value_col]].rename(
                    columns={record_col: "Record ID", value_col: label}
                )
                tables.setdefault(label, []).append(table)
            auxiliary_sheets.append(f"{workbook_path.name}:{sheet}")
            used_this_workbook = True
        if used_this_workbook:
            auxiliary_paths.append(str(workbook_path))

    metadata = {
        "auxiliary_sheets": auxiliary_sheets,
        "auxiliary_paths": auxiliary_paths,
        "auxiliary_columns": sorted(tables),
    }
    return tables, metadata


def _neware_auxiliary_workbooks(path: Path, workbook: Any, pd: Any):
    yield path, workbook
    for sibling in sorted(
        path.parent.glob(f"{path.stem}__*{path.suffix}"), key=lambda p: _natural_key(p.name)
    ):
        if sibling == path or not sibling.is_file():
            continue
        try:
            yield sibling, pd.ExcelFile(sibling)
        except Exception:
            continue


def _merge_auxiliary_tables(frame: Any, tables: dict[str, list[Any]], pd: Any) -> Any:
    if "Record Index" not in frame.columns:
        return frame

    output = frame.copy()
    output["__bds_record_id"] = pd.to_numeric(output["Record Index"], errors="coerce").astype("Int64")
    for label, parts in tables.items():
        if not parts:
            continue
        aux = pd.concat(parts, ignore_index=True, sort=False)
        aux["__bds_record_id"] = pd.to_numeric(aux["Record ID"], errors="coerce").astype("Int64")
        aux = aux[["__bds_record_id", label]].dropna(subset=["__bds_record_id"])
        aux = aux.drop_duplicates("__bds_record_id", keep="last")
        output = output.merge(aux, on="__bds_record_id", how="left")
    return output.drop(columns=["__bds_record_id"])


def _pandas_to_polars_frame(frame: Any, pd: Any) -> pl.DataFrame:
    try:
        return pl.from_pandas(frame)
    except Exception:
        columns: dict[str, Any] = {}
        for column in frame.columns:
            series = frame[column]
            if pd.api.types.is_integer_dtype(series.dtype) or pd.api.types.is_float_dtype(series.dtype):
                columns[str(column)] = pd.to_numeric(series, errors="coerce").to_list()
            else:
                values = series.astype("object").where(pd.notna(series), None).to_list()
                columns[str(column)] = _stringify_mixed_temporal(values)
        return pl.DataFrame(columns, infer_schema_length=10000)


def _has_excel_duration_cells(series: Any) -> bool:
    """Whether a reader returned any duration cell as a datetime or timedelta rather than a time of day."""
    return bool(series.map(lambda cell: isinstance(cell, (datetime, timedelta))).any())


def _stringify_mixed_temporal(values: list[Any]) -> list[Any]:
    """Polars cannot hold time and datetime cells in one column; keep each cell's own text instead."""
    present = [value for value in values if value is not None]
    if len({type(value) for value in present}) > 1 and any(
        isinstance(value, (datetime, time, timedelta)) for value in present
    ):
        return [None if value is None else str(value) for value in values]
    return values


def _is_neware_detail_sheet(name: str) -> bool:
    clean = str(name).strip().lower()
    if _is_neware_detail_voltage_sheet(clean) or _is_neware_detail_temperature_sheet(clean):
        return False
    return clean == "detail" or clean.startswith("detail_") or clean.startswith("detail ")


def _is_neware_record_sheet(name: str) -> bool:
    clean = str(name).strip().lower()
    return clean == "record" or clean.startswith("record_") or clean.startswith("record ")


def _is_neware_context_sheet(name: str) -> bool:
    clean = str(name).strip().lower()
    return clean in {"cycle", "step", "test", "unit"}


def _is_neware_detail_voltage_sheet(name: str) -> bool:
    clean = str(name).strip().lower()
    return clean == "detailvol" or clean.startswith("detailvol_") or clean.startswith("detailvol ")


def _is_neware_detail_temperature_sheet(name: str) -> bool:
    clean = str(name).strip().lower()
    return clean == "detailtemp" or clean.startswith("detailtemp_") or clean.startswith("detailtemp ")


def _neware_detail_sheets(sheet_names: list[str]) -> list[str]:
    return _sort_neware_detail_sheets([name for name in sheet_names if _is_neware_detail_sheet(name)])


def _neware_record_sheets(sheet_names: list[str]) -> list[str]:
    return _sort_neware_detail_sheets([name for name in sheet_names if _is_neware_record_sheet(name)])


def _neware_auxiliary_sheets(sheet_names: list[str]) -> list[str]:
    return [
        name
        for name in sheet_names
        if _is_neware_detail_voltage_sheet(name) or _is_neware_detail_temperature_sheet(name)
    ]


def _sort_neware_detail_sheets(sheet_names: list[str]) -> list[str]:
    return sorted(sheet_names, key=_natural_key)


def _natural_key(value: str) -> list[Any]:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", str(value))]


def _find_record_id_column(columns: Any) -> str | None:
    for column in columns:
        if str(column).strip().lower() in {"record id", "record index"}:
            return str(column)
    return None


def _auxiliary_value_columns(columns: Any) -> list[str]:
    ignored = {
        "record id",
        "record index",
        "step name",
        "relative time(h:min:s.ms)",
        "realtime",
        "gap of voltage",
        "gap of temperature",
    }
    values: list[str] = []
    for column in columns:
        text = str(column).strip()
        lower = text.lower()
        if lower in ignored or lower.startswith("gap of "):
            continue
        if "auxiliary channel" in lower or re.search(r"\btu\d+\s+[ut]\(", lower):
            values.append(text)
    return values


def _standard_auxiliary_column_name(column: str) -> str:
    text = re.sub(r"\s+", " ", str(column).strip())
    text = text.replace("(V)", " / V")
    text = text.replace("(oC)", " / degC")
    text = text.replace("(°C)", " / degC")
    text = text.replace("(C)", " / degC")
    return text


def _is_standard_auxiliary_column(column: str) -> bool:
    text = str(column)
    return text.startswith("Auxiliary channel ") and (" / V" in text or " / degC" in text)


def _is_tu1_temperature_column(column: str) -> bool:
    text = str(column).lower()
    return "tu1" in text and " / degc" in text


def _series_non_decreasing(series: Any) -> bool:
    valid = series.dropna()
    if len(valid) <= 1:
        return True
    return bool((valid.diff().dropna() >= 0).all())


def _datetime_series_non_decreasing(series: Any) -> bool:
    valid = series.dropna()
    if len(valid) <= 1:
        return True
    return bool((valid.diff().dropna().dt.total_seconds() >= 0).all())


def _classify_neware_status(value: Any) -> str | None:
    from .normalization import _classify_status

    return _classify_status(value)


def _float_values(series: pl.Series) -> list[float | None]:
    values: list[float | None] = []
    for value in series.to_list():
        if value is None:
            values.append(None)
            continue
        try:
            values.append(float(value))
        except (TypeError, ValueError):
            values.append(None)
    return values


def _values_for_status(
    values: list[float | None],
    statuses: list[str | None],
    target: str,
) -> list[float | None]:
    output: list[float | None] = []
    for value, status in zip(values, statuses, strict=True):
        if status == target:
            output.append(value)
        elif value == 0:
            output.append(0.0)
        else:
            output.append(None)
    return output


def _first_existing(columns: Any, candidates: tuple[str, ...]) -> str | None:
    exact = {str(column).strip().lower(): str(column) for column in columns}
    for candidate in candidates:
        found = exact.get(candidate.strip().lower())
        if found is not None:
            return found
    slugs = {_slug(column): str(column) for column in columns}
    for candidate in candidates:
        found = slugs.get(_slug(candidate))
        if found is not None:
            return found
    return None


def _clean_optional(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _parse_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None


def _parse_datetime_value(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip()
    if not text:
        return None
    for candidate in (text, text.replace("/", "-"), text.replace("-", ":", 2)):
        with suppress(ValueError):
            return datetime.fromisoformat(candidate)
    with suppress(ValueError):
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    with suppress(ValueError):
        return datetime.strptime(text, "%Y-%m-%d %H-%M-%S")
    return None


_EXCEL_1900_EPOCH = datetime(1899, 12, 30)
_EXCEL_1904_EPOCH = datetime(1904, 1, 1)


def _excel_datetime_seconds(value: datetime, epoch: datetime | None) -> float | None:
    """Seconds of an Excel duration that a reader returned as a datetime on the workbook's epoch.

    openpyxl skips Excel's phantom 29 Feb 1900, so serials 59.x and 60.x both read as 1900-02-28. That
    day, any date before 1900 and a value without a known epoch give None rather than a guess.
    """
    if epoch is None or value != value:
        return None
    if epoch == _EXCEL_1904_EPOCH:
        base = epoch if value >= epoch else None
    elif epoch != _EXCEL_1900_EPOCH:
        base = None
    elif value >= datetime(1900, 3, 1):
        base = epoch
    elif datetime(1900, 1, 1) <= value < datetime(1900, 2, 28):
        base = datetime(1899, 12, 31)
    else:
        base = None
    return None if base is None else (value - base).total_seconds()


def _duration_to_seconds(value: Any, epoch: datetime | None = None) -> float | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _excel_datetime_seconds(value, epoch)
    if isinstance(value, timedelta):
        return value.total_seconds()
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    if ":" not in text:
        try:
            return float(text)
        except ValueError:
            return None
    parts = text.split(":")
    try:
        values = [float(part) for part in parts]
    except ValueError:
        return None
    if len(values) == 3:
        hours, minutes, seconds = values
        return hours * 3600 + minutes * 60 + seconds
    if len(values) == 4:
        days, hours, minutes, seconds = values
        return days * 86400 + hours * 3600 + minutes * 60 + seconds
    return None


def _slug(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value).lower())
