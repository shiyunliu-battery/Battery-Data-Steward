"""Nebula (Fujian Nebula Electronics) BTS workbooks, exported with Chinese or English names.

A workbook holds test information, cycle layer, step layer, programme, log and record layer sheets. The record layer
is the time series: signed current (discharge negative), per-step charge and discharge counters (discharge negative)
and the step number (Step No.) that links each record to the step layer. Nebula does not publish the export format; the column meaning is read from the headers and checked
against the step layer, as for NEWARE record workbooks. Checked against the exports in Battery Data Commons
(bdc_000409).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import polars as pl

from ..exceptions import UnsupportedFormatError
from ..io import _pandas_to_polars, excel_sheet_names
from ..reports import DetectionResult
from .base import AdapterResult
from .counters import discharge_counters_as_magnitudes
from .generic import GenericAdapter

# The workbook is exported with Chinese or English sheet and column names; the layout is the same.
_NAMES = (
    {
        "records": "记录层",
        "steps": "工步层",
        "test": "测试信息",
        "device": "设备",
        "record_id": "记录号",
        "step_id": "工步序号",
        "step_counters": ("单工步充电容量(Ah)", "单工步放电容量(Ah)"),
        "signed_step_counters": ("容量(Ah)", "能量(Wh)"),
    },
    {
        "records": "Record layer",
        "steps": "Step layer",
        "test": "Test information",
        "device": "Device",
        "record_id": "Record number",
        "step_id": "Step No.",
        "step_counters": ("Per-step charge capacity (Ah)", "Per-step discharge capacity (Ah)"),
        "signed_step_counters": ("Capacity (Ah)", "Energy (Wh)"),
    },
)
_COUNTER_RESOLUTION_AH = 1e-4


def _names(sheets: set[str]) -> dict[str, Any] | None:
    return next(
        (names for names in _NAMES if {names["records"], names["steps"], names["test"]} <= sheets), None
    )


class NebulaAdapter(GenericAdapter):
    id = "nebula"
    display_name = "Nebula BTS"
    support_tier = "fixture-backed"
    evidence_tier = "public-fixture-backed"
    extensions = (".xlsx", ".xls")
    raw_current_sign = "charge-positive"
    column_aliases = {
        "test_time_s": ("连续时间(h:min:s.ms)", "Continuous time (h:min:s.ms)"),
        "step_time_s": ("相对时间(h:min:s.ms)", "Relative time (h:min:s.ms)"),
        "date_time": ("绝对时间", "Absolute time"),
        "voltage_v": ("实际电压(V)", "Actual voltage (V)"),
        "current_a": ("实际电流(A)", "Actual current (A)"),
        "power_w": ("实际功率(W)", "Actual power (W)"),
        "record_index": ("记录号", "Record number"),
        "cycle_index": ("循环序号", "Cycle index"),
        "step_index": ("步次", "Step index"),
        "charge_capacity_ah": ("单工步充电容量(Ah)", "Per-step charge capacity (Ah)"),
        "discharge_capacity_ah": ("单工步放电容量(Ah)", "Per-step discharge capacity (Ah)"),
        "charge_energy_wh": ("单工步充电能量(Wh)", "Per-step charge energy (Wh)"),
        "discharge_energy_wh": ("单工步放电能量(Wh)", "Per-step discharge energy (Wh)"),
    }

    def sniff(self, path: Path, sample: str) -> DetectionResult:
        if path.suffix.lower() in self.extensions:
            try:
                names = set(excel_sheet_names(path))
            except Exception:
                names = set()
            if _names(names):
                return DetectionResult(
                    self.id, 0.95, "Nebula test information, step layer and record layer sheets"
                )
        return DetectionResult(self.id, 0.0, "Nebula workbook sheets not found")

    def read_raw_with_metadata(self, path: Path, options: dict[str, Any] | None = None) -> AdapterResult:
        import pandas as pd

        with pd.ExcelFile(path) as book:
            sheet_names = [str(name) for name in book.sheet_names]
            names = _names(set(sheet_names))
            if names is None:
                raise UnsupportedFormatError(
                    f"{path.name}: expected the Nebula test information, step and record sheets."
                )
            records = _pandas_to_polars(pd.read_excel(book, sheet_name=names["records"], dtype=object))
            steps = _pandas_to_polars(pd.read_excel(book, sheet_name=names["steps"], dtype=object))
            test = pd.read_excel(book, sheet_name=names["test"], header=None, dtype=object)
        lines = [str(row[0]) for row in test.itertuples(index=False) if pd.notna(row[0])]
        header = next((index for index, row in test.iterrows() if row.iloc[0] == names["device"]), None)
        test_record = (
            {
                str(k): (None if pd.isna(v) else str(v))
                for k, v in zip(test.iloc[header], test.iloc[header + 1], strict=True)
            }
            if header is not None and header + 1 < len(test)
            else {}
        )
        warnings = []
        record_ids = records[names["record_id"]].cast(pl.Float64, strict=False)
        if (record_ids.diff().drop_nulls() <= 0).any():
            warnings.append(
                "Nebula record numbers do not increase in every record; records were kept in sheet order."
            )
        check = _check_step_counters(records, steps, names["step_id"], names["step_counters"])
        if check["steps_over_resolution"]:
            warnings.append(
                f"Nebula: in {check['steps_over_resolution']} of {check['steps_compared']} step(s) the last record's "
                "per-step capacity differs from the step layer; see metadata['nebula']['step_capacity_check']."
            )
        metadata = {
            "source_format": path.suffix.lower().lstrip("."),
            "backend": "pandas",
            "sheet_names": sheet_names,
            "sheet_name": names["records"],
            "selected_sheets": [names["records"]],
            "raw_rows": records.height,
            "raw_columns": list(records.columns),
            "source_context": {
                "information": lines[1 : header if header is not None else None],
                "test": test_record,
                "source_file": path.name,
                "layout": "Nebula workbook: test information, cycle, step, programme, log and record sheets",
            },
            "nebula": {
                "step_capacity_check": check,
                "signed_step_counters_not_repeated": [
                    name for name in names["signed_step_counters"] if name in records.columns
                ],
            },
            "accumulator_reset_scope": "step",
            "raw_current_sign": self.raw_current_sign,
            "current_sign_basis": "Nebula record layer: actual current is signed, discharge negative",
        }
        return AdapterResult(records, warnings=warnings, metadata=metadata)

    def normalize(self, raw: pl.DataFrame, **kwargs: Any) -> AdapterResult:
        signed = [name for names in _NAMES for name in names["signed_step_counters"] if name in raw.columns]
        result = super().normalize(raw.drop(signed), **kwargs)
        discharge_counters_as_magnitudes(result)
        return result


def _check_step_counters(
    records: pl.DataFrame, steps: pl.DataFrame, step_id: str, counters: tuple[str, ...]
) -> dict[str, Any]:
    """Compare the last record of each step occurrence with the step layer's per-step counters."""
    names = [step_id, *counters]
    if not set(names) <= set(records.columns) or not set(names) <= set(steps.columns):
        return {
            "steps_compared": 0,
            "steps_over_resolution": 0,
            "max_abs_difference": None,
            "resolution_ah": None,
        }
    cast = [pl.col(name).cast(pl.Float64, strict=False) for name in names]
    last = records.select(cast).group_by(step_id).last()
    joined = last.join(steps.select(cast), on=step_id, suffix="_step")
    differences = pl.concat_list([(pl.col(c) - pl.col(f"{c}_step")).abs() for c in counters]).list.max()
    worst = joined.select(differences.alias("d"))["d"]
    return {
        "steps_compared": joined.height,
        "steps_over_resolution": int((worst > _COUNTER_RESOLUTION_AH).sum()),
        "max_abs_difference": worst.max(),
        "resolution_ah": _COUNTER_RESOLUTION_AH,
    }
