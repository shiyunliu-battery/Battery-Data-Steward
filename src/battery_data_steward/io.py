"""Low-level file readers for delimited text and Excel exports."""

from __future__ import annotations

import csv
import importlib
import json
import logging
import os
import re
import struct
import tempfile
import zipfile
from dataclasses import dataclass, field
from io import StringIO
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import numpy as np
import pandas as pd
import polars as pl

from .exceptions import InconsistentSourceError, UnsupportedFeatureError, UnsupportedFormatError
from .mdf import mdf4_signature, read_mdf4

DEFAULT_ENCODINGS = ("utf-8-sig", "utf-8", "cp1252", "gb18030", "latin-1")
logger = logging.getLogger(__name__)


@dataclass
class TableReadResult:
    data: pl.DataFrame
    metadata: dict[str, Any] = field(default_factory=dict)


def read_text(path: str | Path, encodings: tuple[str, ...] = DEFAULT_ENCODINGS) -> tuple[str, str]:
    data = Path(path).read_bytes()
    last_error: UnicodeDecodeError | None = None
    candidates: list[tuple[int, int, str, str]] = []
    for index, encoding in enumerate(encodings):
        try:
            decoded = data.decode(encoding)
        except UnicodeDecodeError as exc:
            last_error = exc
            continue
        if encoding.lower().startswith("utf"):
            return decoded, encoding
        sample = decoded[:65536].lower()
        tokens = ("电压", "电流", "时间", "循环", "工步", "容量", "µa", "μa", "°c", "℃", "mω")
        score = sum(10 for token in tokens if token in sample)
        candidates.append((score, -index, decoded, encoding))
    if candidates:
        _score, _index, decoded, encoding = max(candidates)
        return decoded, encoding
    if last_error is not None:
        raise last_error
    return data.decode("utf-8", errors="replace"), "utf-8"


def sample_text(path: str | Path, limit: int = 65536) -> str:
    path = Path(path)
    if path.suffix.lower() == ".mf4":
        return f"ASAM MDF {mdf4_signature(path) or 'unrecognized'}"[:limit]
    if path.suffix.lower() == ".xlsx":
        try:
            return sample_xlsx(path, limit=limit)
        except Exception:
            try:
                return "\n".join(xlsx_sheet_names(path))[:limit]
            except Exception:
                pass
    if path.suffix.lower() == ".xls":
        try:
            workbook = pd.ExcelFile(path)
            parts: list[str] = []
            for name in workbook.sheet_names[:5]:
                df = pd.read_excel(workbook, sheet_name=name, nrows=20)
                parts.append(str(name))
                parts.append("\t".join(str(col) for col in df.columns))
                parts.append(df.head(5).to_csv(sep="\t", index=False))
            return "\n".join(parts)[:limit]
        except Exception:
            pass
    if path.suffix.lower() == ".mat":
        try:
            return sample_matlab(path, limit=limit)
        except Exception:
            pass
    if path.suffix.lower() == ".parquet":
        try:
            df = pl.read_parquet(path, n_rows=20)
            return ("\t".join(str(col) for col in df.columns) + "\n" + df.head(5).write_csv(separator="\t"))[
                :limit
            ]
        except Exception:
            pass
    if path.suffix.lower() == ".dta":
        text, encoding = read_text(path)
        if gamry_curve_tag(text[:limit]) is not None:
            return text[:limit]
        try:
            result = _read_gamry_zcurve(path, text.splitlines(), encoding)
            header = text.splitlines()[:2]  # EXPLAIN and the experiment TAG
            return "\n".join([*header, "\t".join(str(col) for col in result.data.columns), ""])[:limit]
        except UnsupportedFormatError:
            return text[:limit]
    text, _encoding = read_text(path)
    return text[:limit]


def xlsx_sheet_names(path: str | Path) -> list[str]:
    """Return workbook sheet names without loading worksheet cell data."""
    path = Path(path)
    with zipfile.ZipFile(path) as archive:
        workbook_xml = archive.read("xl/workbook.xml")
    root = ElementTree.fromstring(workbook_xml)
    names: list[str] = []
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] == "sheet":
            name = element.attrib.get("name")
            if name is not None:
                names.append(str(name))
    return names


def sample_xlsx(path: str | Path, *, limit: int = 65536) -> str:
    """Return sheet names plus a small worksheet-cell sample for adapter detection."""
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise UnsupportedFeatureError("Excel .xlsx sampling requires openpyxl.") from exc

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        parts: list[str] = []
        for worksheet in workbook.worksheets[:5]:
            parts.append(str(worksheet.title))
            max_row = min(int(worksheet.max_row or 0), 20)
            max_col = min(int(worksheet.max_column or 0), 50)
            for row in worksheet.iter_rows(
                min_row=1,
                max_row=max_row,
                max_col=max_col,
                values_only=True,
            ):
                if not any(value is not None for value in row):
                    continue
                parts.append("\t".join("" if value is None else str(value) for value in row))
            text = "\n".join(parts)
            if len(text) >= limit:
                return text[:limit]
        return "\n".join(parts)[:limit]
    finally:
        workbook.close()


def read_table(
    path: str | Path,
    *,
    encodings: tuple[str, ...] = DEFAULT_ENCODINGS,
    options: dict[str, Any] | None = None,
) -> pl.DataFrame:
    return read_table_with_metadata(path, encodings=encodings, options=options).data


def read_table_with_metadata(
    path: str | Path,
    *,
    encodings: tuple[str, ...] = DEFAULT_ENCODINGS,
    options: dict[str, Any] | None = None,
) -> TableReadResult:
    path = Path(path)
    options = options or {}
    suffix = path.suffix.lower()
    if suffix == ".ism":
        raise UnsupportedFormatError(
            f"{path.name} is a Zahner Thales binary impedance file; read the ASCII list (.txt) Thales saves with it."
        )
    if suffix == ".mpr":
        return read_biologic_mpr(path)
    if suffix == ".dta":
        return read_gamry_dta(path)
    if suffix == ".mf4":
        data, metadata = read_mdf4(path, options.get("mdf_channels"))
        return TableReadResult(data, metadata)
    if suffix in {".xlsx", ".xls"}:
        return read_excel_with_metadata(
            path,
            sheet=options.get("sheet"),
            sheet_policy=str(options.get("excel_sheets") or "auto"),
        )
    if suffix == ".mat":
        data = read_matlab(path)
        return TableReadResult(
            data,
            {
                "source_format": "matlab",
                "backend": "scipy/h5py",
                "raw_rows": data.height,
                "raw_columns": list(data.columns),
            },
        )
    if suffix == ".parquet":
        data = pl.read_parquet(path)
        return TableReadResult(
            data,
            {
                "source_format": "parquet",
                "backend": "polars",
                "raw_rows": data.height,
                "raw_columns": list(data.columns),
            },
        )
    text, _encoding = read_text(path, (str(options["encoding"]),) if options.get("encoding") else encodings)
    lines = text.splitlines()
    biologic = is_biologic_ascii(path)
    eis_layout = _eis_text_layout(lines) if not biologic else None
    if eis_layout is None:
        header_idx = find_biologic_mpt_header_line(text) if biologic else find_header_line(text)
        delimiter = infer_delimiter_from_lines(lines[header_idx : header_idx + 25])
    else:
        header_idx, delimiter = eis_layout
    header_line = lines[header_idx] if header_idx < len(lines) else ""
    has_header = eis_layout is not None or not _looks_like_data_header_line(header_line, delimiter)
    terminal_field = header_line.endswith(delimiter)
    bitrode_footer = _bitrode_csv_footer(lines, header_idx, delimiter, header_line)
    end = bitrode_footer["source_line"] - 1 if bitrode_footer else len(lines)
    if eis_layout is not None:  # Zahner NFRA lists append harmonic distortion records to the spectrum
        end = next((i for i in range(header_idx, end) if lines[i].strip() == "THD-data:"), end)
    table_text = "\n".join(lines[header_idx:end])
    separator = delimiter
    if eis_layout is not None and delimiter == " ":
        separator = "\t"
        table_text = "\n".join("\t".join(line.split()) for line in lines[header_idx:end])
    source = StringIO(table_text)
    metadata = {
        "source_format": suffix.lstrip(".") or "text",
        "encoding": _encoding,
        "delimiter": delimiter,
        "header_row": header_idx,
        "has_header": has_header,
    }
    if eis_layout is not None and any(
        line.strip().lower() == "smooth samples:" for line in lines[:header_idx]
    ):
        metadata["eis_source_label"] = "Smooth samples"
    if eis_layout is not None and end < len(lines):
        metadata["eis_thd_source_lines"] = [end + 1, len(lines)]
    if bitrode_footer:
        metadata["source_context"] = {"bitrode_footer": bitrode_footer}
    try:
        data = pl.read_csv(
            source,
            separator=separator,
            skip_rows=0,
            has_header=has_header,
            truncate_ragged_lines=True,
            null_values=["", "NaN", "nan", "-", "--"],
            infer_schema_length=None if bitrode_footer else 10000,
        )
        if _looks_like_data_header(data.columns):
            source.seek(0)
            data = pl.read_csv(
                source,
                separator=separator,
                skip_rows=0,
                has_header=False,
                truncate_ragged_lines=True,
                null_values=["", "NaN", "nan", "-", "--"],
                infer_schema_length=10000,
            )
            metadata["has_header"] = False
        if terminal_field and metadata["has_header"]:
            data = _drop_empty_terminal_field(data)
        metadata["raw_rows"] = data.height
        if metadata["has_header"] and not options.get("allow_headerless"):
            data = _set_aside_header_less_rows(data, metadata, header_line, separator)
        data = _drop_unit_row(data)
        before_cleaning = data.height
        data = _drop_empty_rows(data)
        metadata["empty_rows_skipped"] = before_cleaning - data.height
        before_cleaning = data.height
        data = _drop_repeated_header_rows(data)
        metadata["repeated_headers_skipped"] = before_cleaning - data.height
        if not metadata["has_header"]:
            data = _canonicalize_headerless_positions(data)
        if not options.get("allow_headerless"):
            data = _apply_positional_columns(data)
        metadata.update({"backend": "polars", "raw_columns": list(data.columns)})
        return TableReadResult(data, metadata)
    except UnsupportedFormatError:
        raise
    except Exception as exc:
        logger.info("polars CSV reader failed for %s; falling back to pandas: %s", path, exc)
        source.seek(0)
        df = pd.read_csv(
            source,
            sep=separator,
            skiprows=0,
            header=0 if has_header else None,
            engine="python",
            on_bad_lines="warn",
        )
        data = _pandas_to_polars(df)
        if _looks_like_data_header(data.columns):
            source.seek(0)
            df = pd.read_csv(
                source,
                sep=separator,
                skiprows=0,
                header=None,
                engine="python",
                on_bad_lines="warn",
            )
            data = _pandas_to_polars(df)
            metadata["has_header"] = False
        if terminal_field and metadata["has_header"]:
            data = _drop_empty_terminal_field(data)
        metadata["raw_rows"] = data.height
        if metadata["has_header"] and not options.get("allow_headerless"):
            data = _set_aside_header_less_rows(data, metadata, header_line, separator)
        data = _drop_unit_row(data)
        before_cleaning = data.height
        data = _drop_empty_rows(data)
        metadata["empty_rows_skipped"] = before_cleaning - data.height
        before_cleaning = data.height
        data = _drop_repeated_header_rows(data)
        metadata["repeated_headers_skipped"] = before_cleaning - data.height
        if not metadata["has_header"]:
            data = _canonicalize_headerless_positions(data)
        if not options.get("allow_headerless"):
            data = _apply_positional_columns(data)
        metadata.update({"backend": "pandas", "raw_columns": list(data.columns)})
        return TableReadResult(data, metadata)


DIGATRON_COLUMN_ROW_START = ("Step", "Status", "Step Time", "Prog Time")


def _set_aside_header_less_rows(
    data: pl.DataFrame, metadata: dict[str, Any], header_line: str, separator: str
) -> pl.DataFrame:
    """Preserve Digatron annotation-only rows under genuinely blank source headers."""
    if data.is_empty() or not header_line.lstrip(' "').startswith("Step"):
        return data
    fields = [field.strip() for field in next(csv.reader([header_line], delimiter=separator))]
    if tuple(fields[:4]) != DIGATRON_COLUMN_ROW_START:
        return data
    unnamed = [name for name, field in zip(data.columns, fields, strict=False) if not field]
    named = [c for c in data.columns if c not in unnamed]
    if not unnamed or not named:
        return data

    def filled(column: str) -> pl.Expr:
        return pl.col(column).cast(pl.String, strict=False).str.strip_chars().fill_null("") != ""

    mask = data.select(
        ~pl.any_horizontal([filled(c) for c in named]) & pl.any_horizontal([filled(c) for c in unnamed])
    ).to_series()
    positions = mask.arg_true().to_list()
    if not positions:
        return data
    rows = [
        {
            "data_row": position,
            "values": {c: row[c] for c in unnamed if row[c] is not None and str(row[c]).strip()},
        }
        for position, row in zip(
            positions, data.filter(mask).select(unnamed).iter_rows(named=True), strict=True
        )
    ]
    metadata["header_less_rows"] = {"count": len(rows), "rows": rows, "truncated": False}
    return data.filter(~mask)


def _drop_empty_terminal_field(data: pl.DataFrame) -> pl.DataFrame:
    if data.width:
        last = data.columns[-1]
        if last in ("", f"Unnamed: {data.width - 1}") and data[last].null_count() == data.height:
            return data.drop(last)
    return data


def read_excel(path: str | Path, *, sheet: str | int | None = None) -> pl.DataFrame:
    return read_excel_with_metadata(path, sheet=sheet).data


def read_excel_with_metadata(
    path: str | Path,
    *,
    sheet: str | int | None = None,
    sheet_policy: str = "auto",
) -> TableReadResult:
    path = Path(path)
    if sheet is not None:
        data = pd.read_excel(path, sheet_name=sheet)
        if isinstance(data, dict):
            if not data:
                return TableReadResult(pl.DataFrame(), {"source_format": path.suffix.lower().lstrip(".")})
            sheet_name, df = next(iter(data.items()))
        else:
            sheet_name, df = str(sheet), data
        df, excel_header_row = _prepare_excel_dataframe(df)
        frame = _pandas_to_polars(df)
        frame = _drop_unit_row(frame)
        frame = _apply_positional_columns(frame)
        return TableReadResult(
            frame,
            {
                "source_format": path.suffix.lower().lstrip("."),
                "backend": "pandas",
                "sheet_names": [sheet_name],
                "selected_sheets": [sheet_name],
                "sheet_name": sheet_name,
                "excel_header_row": excel_header_row,
                "raw_rows": frame.height,
                "raw_columns": list(frame.columns),
            },
        )

    sheet_names = excel_sheet_names(path)
    preferred_sheet = _preferred_excel_sheet_name(sheet_names, sheet_policy=sheet_policy)
    if preferred_sheet is not None:
        df = pd.read_excel(path, sheet_name=preferred_sheet)
        df, excel_header_row = _prepare_excel_dataframe(df)
        frame = _pandas_to_polars(df)
        frame = _drop_unit_row(frame)
        frame = _apply_positional_columns(frame)
        return TableReadResult(
            frame,
            {
                "source_format": path.suffix.lower().lstrip("."),
                "backend": "pandas",
                "sheet_names": sheet_names,
                "selected_sheets": [preferred_sheet],
                "sheet_name": preferred_sheet,
                "excel_header_row": excel_header_row,
                "raw_rows": frame.height,
                "raw_columns": list(frame.columns),
            },
        )

    # Sheet selection uses the header and the first rows of each sheet (_SHEET_SAMPLE_ROWS, as
    # _score_excel_sheet reads) and whether the sheet holds any data. A sample answers both unless its rows are
    # all blank; only then, and for the selected sheet, is a sheet parsed in full. The workbook is opened once.
    full_sheets: dict[Any, pd.DataFrame] = {}
    with pd.ExcelFile(path) as workbook:
        sheets: dict[Any, pd.DataFrame] = {}
        for name in workbook.sheet_names:
            sample = pd.read_excel(workbook, sheet_name=name, nrows=_SHEET_SAMPLE_ROWS)
            if sample.empty:
                sample = full_sheets[name] = pd.read_excel(workbook, sheet_name=name)
            sheets[name] = sample
        frames: list[tuple[str, pd.DataFrame]] = []
        for name, df in sheets.items():
            if str(name).lower() in {"info", "metadata", "readme"} or df.empty:
                continue
            frames.append((str(name), df))
        if not frames:
            return TableReadResult(
                pl.DataFrame(),
                {
                    "source_format": path.suffix.lower().lstrip("."),
                    "backend": "pandas",
                    "sheet_names": list(sheets),
                    "selected_sheets": [],
                },
            )

        scored = [(name, df, _score_excel_sheet(df)) for name, df in frames]
        selected = (
            scored[0]
            if sheet_policy == "first"
            else _select_excel_sheet(path, scored, sheet_policy=sheet_policy)
        )
        selected_name = next(name for name in sheets if str(name) == selected[0])
        full = full_sheets.get(selected_name)
        if full is None:
            full = pd.read_excel(workbook, sheet_name=selected_name)
    selected_df, excel_header_row = _prepare_excel_dataframe(full)
    data = _pandas_to_polars(selected_df)
    data = _drop_unit_row(data)
    data = _apply_positional_columns(data)
    return TableReadResult(
        data,
        {
            "source_format": path.suffix.lower().lstrip("."),
            "backend": "pandas",
            "sheet_names": list(sheets),
            "selected_sheets": [selected[0]],
            "sheet_name": selected[0],
            "excel_header_row": excel_header_row,
            "raw_rows": data.height,
            "raw_columns": list(data.columns),
        },
    )


def excel_sheet_names(path: Path) -> list[str]:
    if path.suffix.lower() == ".xlsx":
        return xlsx_sheet_names(path)
    if path.suffix.lower() == ".xls":
        import xlrd

        # on_demand reads the sheet list without parsing every sheet
        try:
            with xlrd.open_workbook(str(path), on_demand=True) as book:
                return [str(name) for name in book.sheet_names()]
        except xlrd.XLRDError:
            pass  # not a BIFF workbook, such as an xlsx file saved with an .xls name
    with pd.ExcelFile(path) as workbook:
        return [str(name) for name in workbook.sheet_names]


def _preferred_excel_sheet_name(sheet_names: list[str], *, sheet_policy: str) -> str | None:
    if sheet_policy == "eis":
        eis_sheets = [name for name in sheet_names if _is_eis_excel_sheet(name)]
        return eis_sheets[0] if eis_sheets else None
    if sheet_policy != "auto":
        return None
    channel_sheets = [name for name in sheet_names if _is_arbin_channel_sheet(name)]
    if len(channel_sheets) > 1:
        raise UnsupportedFormatError(
            "Multiple channel sheets require an explicit sheet selection or batch excel_sheets='all'; channels are not silently merged or dropped."
        )
    return channel_sheets[0] if channel_sheets else None


def _select_excel_sheet(
    path: Path, scored: list[tuple[str, pd.DataFrame, int]], *, sheet_policy: str = "auto"
) -> tuple[str, pd.DataFrame, int]:
    if len(scored) == 1:
        return scored[0]

    if sheet_policy == "eis":
        eis = [item for item in scored if _is_eis_excel_sheet(item[0])]
        if len(eis) == 1:
            return eis[0]

    channel = [item for item in scored if _is_arbin_channel_sheet(item[0])]
    if len(channel) == 1:
        return channel[0]

    positive = [item for item in scored if item[2] > 0]
    candidates = positive or scored
    best_score = max(score for _name, _df, score in candidates)
    best = [item for item in candidates if item[2] == best_score]
    if len(best) == 1 and (best_score > 0 or len(candidates) == 1):
        return best[0]

    names = ", ".join(name for name, _df, score in best)
    raise UnsupportedFormatError(
        f"Excel file {path} has multiple plausible data sheets ({names}); "
        "export the record sheet as CSV or keep only one data sheet before conversion."
    )


_SHEET_SAMPLE_ROWS = 30


def _score_excel_sheet(df: pd.DataFrame) -> int:
    score = _score_header_values(df.columns)
    for _idx, row in df.head(_SHEET_SAMPLE_ROWS).iterrows():
        score = max(score, _score_header_values(row.to_list()))
    return score


def _score_header_values(values: Any) -> int:
    header_tokens = (
        "time",
        "test",
        "voltage",
        "current",
        "cycle",
        "step",
        "capacity",
        "energy",
        "电压",
        "电流",
        "时间",
    )
    text = " ".join(str(value).lower() for value in values if not pd.isna(value))
    return sum(token in text for token in header_tokens)


def _is_arbin_channel_sheet(name: str) -> bool:
    clean = str(name).strip().lower()
    return bool(re.match(r"^channel[_ -]?\d", clean))


def _is_eis_excel_sheet(name: str) -> bool:
    clean = str(name).strip().lower()
    return clean.startswith("acim") or "impedance" in clean or clean in {"eis", "eis data"}


def _prepare_excel_dataframe(df: pd.DataFrame) -> tuple[pd.DataFrame, int | None]:
    """Promote an in-sheet header row when Excel has title or metadata rows."""
    df = df.dropna(axis=0, how="all").dropna(axis=1, how="all")
    if df.empty:
        return df, None

    current_score = _score_header_values(df.columns)
    best_row: int | None = None
    best_score = current_score
    for position, (_idx, row) in enumerate(df.head(30).iterrows()):
        score = _score_header_values(row.to_list())
        if score > best_score:
            best_score = score
            best_row = position

    if best_row is None or best_score < 2:
        return df, None

    header = df.iloc[best_row].to_list()
    data = df.iloc[best_row + 1 :].reset_index(drop=True)
    data.columns = _dedupe_excel_columns(header)
    data = data.dropna(axis=0, how="all").dropna(axis=1, how="all")
    return data, best_row


def _dedupe_excel_columns(values: list[Any]) -> list[str]:
    names: list[str] = []
    seen: dict[str, int] = {}
    for index, value in enumerate(values):
        if pd.isna(value) or not str(value).strip() or str(value).lower().startswith("unnamed:"):
            name = f"column_{index + 1}"
        else:
            name = str(value).strip()
        count = seen.get(name, 0)
        seen[name] = count + 1
        if count:
            name = f"{name}_{count}"
        names.append(name)
    return names


def _pandas_to_polars(df: pd.DataFrame) -> pl.DataFrame:
    try:
        return pl.from_pandas(df)
    except Exception as exc:
        logger.info("polars from_pandas failed; using dtype-normalized fallback: %s", exc)

    columns: dict[str, Any] = {}
    for column in df.columns:
        series = df[column]
        if pd.api.types.is_integer_dtype(series.dtype) or pd.api.types.is_float_dtype(series.dtype):
            columns[str(column)] = pd.to_numeric(series, errors="coerce").to_list()
        elif pd.api.types.is_bool_dtype(series.dtype):
            columns[str(column)] = series.astype("object").where(pd.notna(series), None).to_list()
        else:
            columns[str(column)] = series.astype("object").where(pd.notna(series), None).to_list()
    series_list = [pl.Series(name, values, strict=False) for name, values in columns.items()]
    return pl.DataFrame(series_list)


def read_biologic_mpr(path: str | Path) -> TableReadResult:
    """Read a BioLogic EC-Lab binary .mpr file through the optional galvani backend."""
    path = Path(path)
    try:
        galvani = importlib.import_module("galvani")
    except ImportError as exc:
        raise UnsupportedFeatureError(
            "BioLogic .mpr requires the optional galvani backend. "
            "Install with battery-data-steward[mpr], or export .mpt text from EC-Lab."
        ) from exc

    bio_logic = galvani.BioLogic
    try:
        mpr = bio_logic.MPRfile(str(path))
    except NotImplementedError as exc:
        peis = _read_biologic_peis_v11(path, bio_logic)
        if peis is None:
            raise UnsupportedFormatError(
                f"{path.name}: galvani cannot read this .mpr layout ({exc}); export .mpt text from EC-Lab."
            ) from exc
        return peis
    raw_data = getattr(mpr, "data", None)
    if raw_data is None:
        raise UnsupportedFormatError(f"BioLogic .mpr file {path} did not expose a data table.")

    df = pd.DataFrame(raw_data)
    df.columns = [_decode_mpr_column_name(column) for column in df.columns]
    data = _pandas_to_polars(df)
    metadata: dict[str, Any] = {
        "source_format": "mpr",
        "backend": "galvani",
        "raw_rows": data.height,
        "raw_columns": list(data.columns),
    }
    loop_index = getattr(mpr, "loop_index", None)
    if loop_index is not None:
        metadata["biologic_mpr_loop_count"] = len(loop_index)
    for attribute in ("version", "timestamp", "techniques", "settings", "modules"):
        value = getattr(mpr, attribute, None)
        if value is None:
            continue
        if isinstance(value, (str, int, float, bool)):
            metadata[f"biologic_mpr_{attribute}"] = value
        else:
            metadata[f"biologic_mpr_{attribute}"] = str(value)
    return TableReadResult(data, metadata)


# Column order verified in the native PEIS exports documented in the BDC audit.
_PEIS_V11_COLUMN_IDS = (32, 37, 38, 36, 35, 4, 6, 8, 169, 172, 24, 39, 33, 34, 131, 206, 368)
_PEIS_V11_HEADER_SIZE = 1007


def _read_biologic_peis_v11(path: Path, bio_logic: Any) -> TableReadResult | None:
    """Decode the verified PEIS layout with temperature and working-electrode energy."""
    with path.open("rb") as source:
        if source.read(len(bio_logic.MPR_MAGIC)) != bio_logic.MPR_MAGIC:
            return None
        modules = {
            module["shortname"].strip(): module
            for module in bio_logic.read_VMP_modules(source, read_module_data=False)
        }
        settings = modules.get(b"VMP Set")
        module = modules.get(b"VMP data")
        if settings is None or module is None or module.get("unknown2") != 11:
            return None
        source.seek(settings["offset"])
        if source.read(1) != b"\x1d":  # BioLogic technique ID for PEIS
            return None

        source.seek(module["offset"])
        header = source.read(min(module["length"], _PEIS_V11_HEADER_SIZE))
        if len(header) != _PEIS_V11_HEADER_SIZE:
            return None
        rows, column_count = struct.unpack_from("<IB", header)
        if column_count != len(_PEIS_V11_COLUMN_IDS):
            return None
        if struct.unpack_from(f">{column_count}H", header, 5) != _PEIS_V11_COLUMN_IDS:
            return None

        base_dtype, _ = bio_logic.VMPdata_dtype_from_colIDs(_PEIS_V11_COLUMN_IDS[:-2])
        dtype = np.dtype([*base_dtype.descr, ("Temperature/°C", "<f4"), ("Energy we/W.h", "<f8")])
        measurement_bytes = rows * dtype.itemsize
        if module["length"] != len(header) + measurement_bytes:
            raise InconsistentSourceError(
                "BioLogic PEIS .mpr record count does not match its data module length."
            )
        if rows == 0:
            raise UnsupportedFormatError("BioLogic PEIS .mpr contains no recorded measurements.")
        raw = pd.DataFrame(np.frombuffer(source.read(measurement_bytes), dtype=dtype, count=rows))

    data = _pandas_to_polars(raw)
    return TableReadResult(
        data,
        {
            "source_format": "mpr",
            "backend": "galvani",
            "raw_rows": rows,
            "raw_columns": data.columns,
            "biologic_mpr_version": 11,
            "biologic_mpr_techniques": "PEIS",
        },
    )


def _decode_mpr_column_name(column: Any) -> str:
    if isinstance(column, bytes):
        for encoding in ("utf-8", "latin-1"):
            try:
                return column.decode(encoding).strip()
            except UnicodeDecodeError:
                continue
        return column.decode("utf-8", errors="replace").strip()
    return str(column).strip()


# Framework curve experiments read as time series, with the columns and units their CURVE table must state. The
# cell current (Im) follows the anodic convention; an open-circuit potential curve (CORPOT) records no current.
GAMRY_CURVE_COLUMNS = {
    "PWR800_CHARGE": {"Pt": "#", "T": "s", "Vf": "V", "Im": "A", "Pwr": "W"},
    "PWR800_DISCHARGE": {"Pt": "#", "T": "s", "Vf": "V", "Im": "A", "Pwr": "W"},
    "CORPOT": {"Pt": "#", "T": "s", "Vf": "V vs. Ref."},
}
# Temp holds zero, or -327.67 at the export's precision, in every record when no thermocouple is attached.
GAMRY_NO_THERMOCOUPLE = {0.0, -327.67}
# Position of the Over flag for the auxiliary input ADC; it does not concern the cell voltage or current.
GAMRY_AUXILIARY_OVERLOAD = 11


def gamry_curve_tag(sample: str) -> str | None:
    """Identify a native Framework curve file read as a time series from its experiment tag."""
    lines = sample.splitlines()
    if len(lines) < 2 or lines[0].partition("\t")[0].strip().upper() != "EXPLAIN":
        return None
    fields = lines[1].upper().split("\t")
    if len(fields) >= 2 and fields[0] == "TAG" and fields[1] in GAMRY_CURVE_COLUMNS:
        return fields[1]
    return None


def read_gamry_dta(path: str | Path) -> TableReadResult:
    """Read an impedance spectrum or a native Gamry curve (power charge/discharge, open-circuit potential)."""
    path = Path(path)
    text, encoding = read_text(path)
    lines = text.splitlines()
    tag = gamry_curve_tag(text[:1024])
    if tag is not None:
        return _read_gamry_curve(path, lines, encoding, tag)
    return _read_gamry_zcurve(path, lines, encoding)


def _read_gamry_curve(path: Path, lines: list[str], encoding: str, tag: str) -> TableReadResult:
    tables = [index for index, line in enumerate(lines) if line.upper().startswith("CURVE\tTABLE\t")]
    if len(tables) != 1 or tables[0] + 2 >= len(lines):
        raise UnsupportedFormatError(f"Expected one Gamry CURVE table in {path}.")
    index = tables[0]
    count_text = lines[index].split("\t")[2].strip()
    if not count_text.isdecimal() or int(count_text) == 0:
        raise UnsupportedFormatError(f"Invalid Gamry CURVE point count in {path}: {count_text!r}.")
    expected_rows = int(count_text)
    headers = lines[index + 1].strip().split("\t")
    units = lines[index + 2].strip().split("\t")
    stated_units = dict(zip(headers, units, strict=False))
    required = GAMRY_CURVE_COLUMNS[tag]
    if (
        len(headers) != len(units)
        or len(set(headers)) != len(headers)
        or any(stated_units.get(column) != unit for column, unit in required.items())
    ):
        raise UnsupportedFormatError(
            f"Gamry {tag} CURVE columns or units do not match the documented layout in {path}."
        )

    rows = []
    for index_in_file, line in enumerate(lines[index + 3 :], start=index + 4):
        if not line.startswith("\t"):
            break
        fields = line[1:].split("\t")
        if len(fields) != len(headers):
            raise UnsupportedFormatError(
                f"Invalid Gamry CURVE data at source line {index_in_file} in {path}."
            )
        rows.append(fields)
    if len(rows) != expected_rows:
        raise UnsupportedFormatError(
            f"Gamry CURVE in {path} declares {expected_rows} points but contains {len(rows)} rows."
        )
    data = pl.DataFrame(rows, schema=headers, orient="row")
    metadata: dict[str, Any] = {
        "source_format": "gamry-dta",
        "backend": "native-curve",
        "encoding": encoding,
        "header_row": index + 1,
        "gamry_experiment": tag,
        "gamry_curve_units": stated_units,
        "raw_rows": data.height,
        "raw_columns": list(data.columns),
    }
    if "Over" in data.columns:
        # One character per overload type, "." where none occurred; the position names the type.
        positions: dict[str, int] = {}
        cell = 0
        for flags in data["Over"].to_list():
            found = [(position, c) for position, c in enumerate(flags, start=1) if c != "."]
            cell += any(position != GAMRY_AUXILIARY_OVERLOAD for position, _ in found)
            for position, character in found:
                positions[f"{position}:{character}"] = positions.get(f"{position}:{character}", 0) + 1
        metadata["gamry_overloads"] = {"cell_records": cell, "position_counts": positions}
    if "Temp" in data.columns:
        readings = {round(_parse_numeric_text(value) or 0.0, 2) for value in data["Temp"].to_list()}
        metadata["gamry_thermocouple"] = "not attached" if readings <= GAMRY_NO_THERMOCOUPLE else "attached"
    return TableReadResult(data.with_columns(pl.lit(tag).alias("Gamry experiment")), metadata)


def _read_gamry_zcurve(path: Path, lines: list[str], encoding: str) -> TableReadResult:
    headers, units, data_start = _find_gamry_zcurve_table(lines, path)
    rows: list[list[str]] = []
    for line in lines[data_start:]:
        stripped = line.strip()
        if not stripped:
            if rows:
                break
            continue
        upper = stripped.upper()
        if upper.startswith(("EXPERIMENTABORTED", "STOPABORT", "TAG", "CURVE", "EOC")):
            break
        cells = stripped.split("\t")
        if len(cells) != len(headers):
            if rows:
                break
            continue
        rows.append(cells)

    if not rows:
        raise UnsupportedFormatError(f"No Gamry ZCURVE data rows found in {path}.")

    data = pl.DataFrame(rows, schema=headers, orient="row")
    for column in data.columns:
        parsed = [_parse_numeric_text(value) for value in data[column].to_list()]
        if any(value is not None for value in parsed):
            data = data.with_columns(pl.Series(column, parsed, dtype=pl.Float64))

    return TableReadResult(
        data,
        {
            "source_format": "gamry-dta",
            "backend": "native-zcurve",
            "encoding": encoding,
            "header_row": data_start - 2,
            "gamry_zcurve_units": dict(zip(headers, units, strict=False)),
            "raw_rows": data.height,
            "raw_columns": list(data.columns),
        },
    )


def _find_gamry_zcurve_table(lines: list[str], path: Path) -> tuple[list[str], list[str], int]:
    for index, line in enumerate(lines):
        if not line.strip().upper().startswith("ZCURVE"):
            continue
        if index + 1 >= len(lines):
            break
        headers = [cell.strip() for cell in lines[index + 1].strip().split("\t")]
        units = (
            [cell.strip() for cell in lines[index + 2].strip().split("\t")] if index + 2 < len(lines) else []
        )
        if headers and any(_slug(header) in {"freq", "zreal", "zimag"} for header in headers):
            return headers, units, index + 3
    raise UnsupportedFormatError(f"Could not find a Gamry ZCURVE table in {path}.")


def _parse_numeric_text(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).strip().replace(",", ".")
    if text in {"", "-", "--", "nan", "NaN"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def sample_matlab(path: str | Path, *, limit: int = 65536) -> str:
    variables = _load_matlab_variables(path)
    lines: list[str] = []
    for name, value in variables.items():
        shape = getattr(value, "shape", None)
        dtype = getattr(value, "dtype", None)
        lines.append(f"{name}\tshape={shape}\tdtype={dtype}")
    return "\n".join(lines)[:limit]


def read_matlab(path: str | Path) -> pl.DataFrame:
    variables = _load_matlab_variables(path)
    vector_frame = _matlab_vectors_to_frame(variables)
    if vector_frame is not None:
        return vector_frame

    matrix_frame = _matlab_matrix_to_frame(variables)
    if matrix_frame is not None:
        return matrix_frame

    raise UnsupportedFormatError(
        f"No MATLAB variables could be mapped to time/voltage/current columns. Variables: {list(variables)}"
    )


def _load_matlab_variables(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    try:
        import scipy.io
    except ImportError as exc:
        raise UnsupportedFeatureError(
            "MATLAB files require the optional MATLAB dependencies. "
            "Install with battery-data-steward[matlab]."
        ) from exc

    try:
        loaded = scipy.io.loadmat(path, squeeze_me=True, struct_as_record=False)
        return _flatten_matlab_variables({k: v for k, v in loaded.items() if not k.startswith("__")})
    except NotImplementedError:
        return _load_hdf5_matlab_variables(path)


def _load_hdf5_matlab_variables(path: Path) -> dict[str, Any]:
    import numpy as np

    try:
        import h5py
    except ImportError as exc:
        raise UnsupportedFeatureError(
            "MATLAB v7.3 files require h5py. Install with battery-data-steward[matlab]."
        ) from exc

    values: dict[str, Any] = {}
    with h5py.File(path, "r") as handle:
        _flatten_hdf5_group(handle, "", values, np)
    return _flatten_matlab_variables(values)


def _flatten_hdf5_group(group: Any, prefix: str, values: dict[str, Any], np: Any) -> None:
    for key in group:
        item = group[key]
        name = f"{prefix}_{key}" if prefix else str(key)
        if hasattr(item, "keys"):
            _flatten_hdf5_group(item, name, values, np)
            continue
        if hasattr(item, "shape"):
            array = np.array(item)
            if array.ndim > 1:
                array = array.T
            values[name] = array.squeeze()


def _flatten_matlab_variables(variables: dict[str, Any]) -> dict[str, Any]:
    flattened: dict[str, Any] = {}
    for key, value in variables.items():
        _flatten_matlab_value(str(key), value, flattened, depth=0)
    return flattened


def _flatten_matlab_value(name: str, value: Any, output: dict[str, Any], *, depth: int) -> None:
    if depth > 6:
        output[name] = value
        return
    import numpy as np

    if hasattr(value, "_fieldnames"):
        for fieldname in getattr(value, "_fieldnames", []) or []:
            _flatten_matlab_value(f"{name}_{fieldname}", getattr(value, fieldname), output, depth=depth + 1)
        return
    array = np.asarray(value)
    if array.dtype == object:
        squeezed = array.squeeze()
        if squeezed.shape == ():
            _flatten_matlab_value(name, squeezed.item(), output, depth=depth + 1)
            return
        items = squeezed.reshape(-1).tolist()
        if all(_is_matlab_scalar_leaf(item) for item in items):
            output[name] = squeezed
            return
        for index, item in enumerate(items):
            _flatten_matlab_value(f"{name}_{index}", item, output, depth=depth + 1)
        return
    output[name] = value


def _is_matlab_scalar_leaf(value: Any) -> bool:
    if hasattr(value, "_fieldnames"):
        return False
    import numpy as np

    array = np.asarray(value)
    return array.shape == ()


def _matlab_vectors_to_frame(variables: dict[str, Any]) -> pl.DataFrame | None:
    import numpy as np

    aliases = {
        "Time": ("time", "time_data", "test_time", "testtime", "seconds", "sec", "t"),
        "Voltage": ("voltage", "voltage_data", "volt", "volts", "u", "v", "ewe", "ecell"),
        "Current": ("current", "current_data", "cur", "cur_data", "curr", "i", "amps", "ampere"),
        "Cycle": ("cycle", "cycle_index", "cycleindex", "cycleid"),
        "Step": ("step", "step_index", "stepindex", "stepid"),
        "SOC": ("soc", "stateofcharge"),
        "Temperature": ("temperature", "temperature_data", "temp", "temp_data", "degc"),
    }
    alias_slugs = {label: tuple(_slug(alias) for alias in names) for label, names in aliases.items()}
    selected: dict[str, list[float | int | None]] = {}
    expected_length: int | None = None
    for label, names in alias_slugs.items():
        # Whole-name and trailing-segment matches take precedence over loose suffix
        # matches, so that e.g. ``data_time`` wins over ``data_current`` for Time.
        for loose in (False, True):
            matched = False
            for name, value in variables.items():
                if not _matlab_name_matches(name, names, loose=loose):
                    continue
                array = np.asarray(value).squeeze()
                if array.ndim != 1 or array.size == 0:
                    continue
                if expected_length is None:
                    expected_length = int(array.size)
                if int(array.size) != expected_length:
                    continue
                selected[label] = _array_to_values(array)
                matched = True
                break
            if matched:
                break
    if {"Time", "Voltage", "Current"}.issubset(selected):
        return pl.DataFrame(selected)
    paired = _matlab_paired_vectors_to_frame(variables)
    if paired is not None:
        return paired
    return None


_MATLAB_NAME_SEGMENT = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")
_MATLAB_MIN_LOOSE_ALIAS = 3


def _matlab_name_matches(name: str, aliases: tuple[str, ...], *, loose: bool) -> bool:
    """Match a flattened MATLAB variable name against slugged aliases.

    Strict matching accepts the whole name or a trailing run of its name segments
    (``Dataset_U`` -> ``u``, ``data_time`` -> ``time``). Loose matching also accepts
    a plain slug suffix, but only for aliases of at least three characters: a
    one- or two-letter alias such as ``t`` must not match ``data_current``.
    """
    slug = _slug(name)
    if slug in aliases:
        return True
    segments = _MATLAB_NAME_SEGMENT.findall(str(name))
    trailing = {_slug("".join(segments[index:])) for index in range(1, len(segments))}
    if trailing & set(aliases):
        return True
    if not loose:
        return False
    return any(len(alias) >= _MATLAB_MIN_LOOSE_ALIAS and slug.endswith(alias) for alias in aliases)


def _matlab_paired_vectors_to_frame(variables: dict[str, Any]) -> pl.DataFrame | None:
    import numpy as np

    by_suffix: dict[str, dict[str, list[float | int | None]]] = {}
    for name, value in variables.items():
        array = np.asarray(value).squeeze()
        if array.ndim != 1 or array.size == 0:
            continue
        slug = _slug(name)
        kind: str | None = None
        suffix = slug
        for prefix, label in (
            ("current", "Current"),
            ("cur", "Current"),
            ("voltage", "Voltage"),
            ("volt", "Voltage"),
            ("time", "Time"),
            ("t", "Time"),
            ("temperature", "Temperature"),
            ("temp", "Temperature"),
        ):
            if slug == prefix or slug.startswith(prefix):
                kind = label
                suffix = slug.removeprefix(prefix).strip("_")
                break
        if kind is None:
            continue
        by_suffix.setdefault(suffix, {})[kind] = _array_to_values(array)

    for values in by_suffix.values():
        if {"Time", "Voltage", "Current"}.issubset(values):
            lengths = {len(v) for v in values.values()}
            if len(lengths) == 1:
                return pl.DataFrame(values)
    return None


def _matlab_matrix_to_frame(variables: dict[str, Any]) -> pl.DataFrame | None:
    import numpy as np

    matrices = []
    for name, value in variables.items():
        array = np.asarray(value).squeeze()
        if array.ndim == 2 and min(array.shape) >= 3:
            if _matlab_ocv_grid(name, array.shape, variables):
                continue
            matrices.append((name, array))
    if not matrices:
        return None

    name, array = max(matrices, key=lambda item: item[1].shape[0])
    lower_name = name.lower()
    if "ocv" in lower_name and array.shape[1] >= 8:
        return pl.DataFrame(
            {
                "Time": _array_to_values(array[:, 2]),
                "Current": _array_to_values(array[:, 6]),
                "Voltage": _array_to_values(array[:, 7]),
            }
        )
    if array.shape[1] == 3:
        return pl.DataFrame(
            {
                "Time": _array_to_values(array[:, 0]),
                "Voltage": _array_to_values(array[:, 1]),
                "Current": _array_to_values(array[:, 2]),
            }
        )
    return None


def _matlab_ocv_grid(name: str, shape: tuple[int, ...], variables: dict[str, Any]) -> bool:
    """Recognize an OCV lookup table with separately named SOC and temperature coordinates."""
    import numpy as np

    parent, _, field = name.rpartition("_")
    if _slug(field) not in {"ocv", "opencircuitvoltage"}:
        return False
    axes: dict[str, set[int]] = {"soc": set(), "temperature": set()}
    for key, value in variables.items():
        container, _, coordinate = key.rpartition("_")
        if container != parent:
            continue
        vector = np.asarray(value).squeeze()
        if vector.ndim != 1:
            continue
        coordinate = _slug(coordinate)
        if coordinate in {"soc", "stateofcharge"}:
            axes["soc"].add(vector.size)
        elif coordinate in {"temp", "temperature"}:
            axes["temperature"].add(vector.size)
    first, second = shape
    return (first in axes["soc"] and second in axes["temperature"]) or (
        second in axes["soc"] and first in axes["temperature"]
    )


def _array_to_values(array: Any) -> list[float | int | None]:
    import math

    import numpy as np

    values: list[float | int | None] = []
    for value in np.asarray(array).reshape(-1).tolist():
        if value is None:
            values.append(None)
            continue
        if isinstance(value, (int, np.integer)):
            values.append(int(value))
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            values.append(None)
            continue
        values.append(number if math.isfinite(number) else None)
    return values


def infer_delimiter(line: str) -> str:
    if not line:
        return ","
    candidates = [",", "\t", ";", "|"]
    best = max(candidates, key=lambda sep: line.count(sep))
    if line.count(best) > 0:
        return best
    return " " if re.search(r"\S+\s+\S+", line.strip()) else ","


def _eis_text_layout(lines: list[str]) -> tuple[int, str] | None:
    """A named spectrum header and matching data rows outrank punctuation counts."""
    from .eis import looks_like_eis_columns

    for index, line in enumerate(lines[:200]):
        lowered = line.lower()
        if "freq" not in lowered:
            continue
        for separator in ("\t", ";", ",", "|", " "):
            fields = _text_fields(line, separator)
            if len(fields) < 3 or not looks_like_eis_columns(fields):
                continue
            subsequent = [
                values
                for row in lines[index + 1 : index + 10]
                if any(values := _text_fields(row, separator)) and values != fields
            ][:3]
            if subsequent and all(
                len(values) == len(fields)
                and any(re.fullmatch(r"[+-]?\d+(?:[.,]\d+)?(?:[eE][+-]?\d+)?", value) for value in values)
                for values in subsequent
            ):
                return index, separator
    return None


def _text_fields(line: str, separator: str) -> list[str]:
    if separator == " ":
        return line.split()
    return [cell.strip() for cell in next(csv.reader([line], delimiter=separator))]


def _bitrode_csv_footer(
    lines: list[str], header: int, delimiter: str, header_line: str
) -> dict[str, Any] | None:
    """Read the record count at the end of a Bitrode VisuaLCN export."""
    if (
        delimiter != ","
        or not header_line
        or not looks_like_bitrode_csv(_text_fields(header_line, delimiter))
    ):
        return None
    last = next((index for index in range(len(lines) - 1, header, -1) if lines[index].strip()), header)
    footer = re.fullmatch(
        r"Total Number of Data Lines in the Database:\s*(\d+)", lines[last].strip(), flags=re.IGNORECASE
    )
    if footer is None:
        return None
    expected = int(footer[1])
    observed = sum(bool(line.strip()) for line in lines[header + 1 : last])
    if expected != observed:
        raise InconsistentSourceError(
            f"Bitrode CSV footer declares {expected} data rows, but the file contains {observed}."
        )
    return {"source_line": last + 1, "declared_rows": expected, "text": lines[last]}


def looks_like_bitrode_csv(columns: list[str]) -> bool:
    required = {"total time", "instantaneous amps", "instantaneous volts", "data acquisition flag"}
    return required <= {column.strip().lower() for column in columns}


def infer_delimiter_from_lines(lines: list[str]) -> str:
    candidates = [",", "\t", ";", "|", " "]
    nonempty = [line for line in lines if line.strip()][:25]
    if not nonempty:
        return ","
    scores: dict[str, float] = dict.fromkeys(candidates, 0.0)
    for candidate in candidates:
        row_lengths: list[int] = []
        residual_delimiters = 0
        for line in nonempty:
            try:
                cells = next(csv.reader([line], delimiter=candidate))
            except csv.Error:
                continue
            row_lengths.append(len(cells))
            if candidate != ";":
                residual_delimiters += sum(";" in cell for cell in cells)
        useful_lengths = [length for length in row_lengths if length > 1]
        if not useful_lengths:
            continue
        median = sorted(useful_lengths)[len(useful_lengths) // 2]
        consistent = sum(length == median for length in useful_lengths)
        spread = max(useful_lengths) - min(useful_lengths)
        scores[candidate] = median * 10 + consistent * 5 - spread * 3 - residual_delimiters * 4
        scores[candidate] += sum(line.count(candidate) for line in nonempty) * 0.2
    non_space = [candidate for candidate in candidates if candidate != " "]
    best_non_space = max(non_space, key=lambda sep: scores[sep])
    if scores[best_non_space] > 0:
        return best_non_space
    return " " if scores[" "] > 0 else best_non_space


def _looks_like_data_header(columns: list[str]) -> bool:
    if not columns:
        return False
    suspicious = sum(_looks_like_data_token(str(column)) for column in columns)
    return suspicious >= max(2, int(len(columns) * 0.6))


def _looks_like_data_header_line(line: str, delimiter: str) -> bool:
    if not line.strip():
        return False
    cells = [cell.strip() for cell in next(csv.reader([line], delimiter=delimiter))]
    if len(cells) < 2:
        return False
    suspicious = sum(_looks_like_data_token(cell) for cell in cells)
    return suspicious >= max(2, int(len(cells) * 0.6))


def _looks_like_data_token(value: str) -> bool:
    text = str(value).strip()
    if not text:
        return True
    if re.match(r"^\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}(?:\s+\d{1,2}:\d{2}:\d{2}(?:\.\d+)?)?", text):
        return True
    if re.match(r"^-?\d+(?:[.,]\d+)?(?:e[+-]?\d+)?$", text, flags=re.IGNORECASE):
        return True
    if re.fullmatch(r"(?:\d+d\s*)?\d{1,2}:\d{2}:\d{2}(?:[.,]\d+)?", text, flags=re.IGNORECASE):
        return True
    if re.fullmatch(r"[+-]?\d+(?:[.,]\d+)?\s*(?:m?[AVW]|m?Ohms?|Ω|°C|%)", text):
        return True
    return bool(re.match(r"^column_\d+$|^_\d+$", text, flags=re.IGNORECASE))


def _canonicalize_headerless_positions(data: pl.DataFrame) -> pl.DataFrame:
    """Give headerless fields stable, one-based column labels across reader backends."""
    if not _looks_like_generic_columns(data.columns):
        return data
    expected = [f"column_{index}" for index in range(1, data.width + 1)]
    if data.columns == expected:
        return data
    # Some Polars versions use column_0 while others use column_1; source
    # positions must not depend on the installed Polars or pandas version.
    return data.rename(dict(zip(data.columns, expected, strict=True)))


def _apply_positional_columns(data: pl.DataFrame) -> pl.DataFrame:
    if data.width < 10:
        return data
    if not _looks_like_generic_columns(data.columns):
        return data
    if data.is_empty():
        return data
    raise UnsupportedFormatError(
        "Headerless wide tables require an explicit column-mapping profile; positional vendor layouts are not guessed."
    )


def _drop_repeated_header_rows(data: pl.DataFrame) -> pl.DataFrame:
    if data.is_empty() or not data.columns:
        return data
    repeated = pl.all_horizontal(
        [
            pl.col(c).cast(pl.String, strict=False).str.strip_chars().str.to_lowercase()
            == str(c).strip().lower()
            for c in data.columns
        ]
    )
    return data.filter(~repeated.fill_null(False))


def _drop_empty_rows(data: pl.DataFrame) -> pl.DataFrame:
    if data.is_empty() or not data.columns:
        return data
    return data.filter(
        pl.any_horizontal(
            [
                pl.col(c).cast(pl.String, strict=False).str.strip_chars().fill_null("") != ""
                for c in data.columns
            ]
        )
    )


def _drop_unit_row(data: pl.DataFrame) -> pl.DataFrame:
    if data.is_empty():
        return data
    values = list(data.row(0))
    if not _looks_like_unit_row(values):
        return data
    return data.slice(1)


def _looks_like_unit_row(values: list[Any]) -> bool:
    unit_like = 0
    data_like = 0
    for value in values:
        text = "" if value is None else str(value).strip()
        if not text:
            continue
        if _looks_like_data_token(text):
            data_like += 1
            continue
        if re.match(r"^\[?[A-Za-zµμ°%/(). -]+\]?$", text):
            unit_like += 1
    return unit_like >= 2 and data_like == 0


def _looks_like_generic_columns(columns: list[str]) -> bool:
    return all(re.match(r"^column_\d+$|^_\d+$|^\d+$", str(column), flags=re.IGNORECASE) for column in columns)


_BIOLOGIC_ASCII_BANNER = re.compile(rb"(?:EC|BT)-Lab ASCII FILE\s*$", re.IGNORECASE)


def is_biologic_ascii(path: Path) -> bool:
    """An EC-Lab or BT-Lab text export: named .mpt, or saved under another name with the same first line."""
    if path.suffix.lower() == ".mpt":
        return True
    with path.open("rb") as handle:
        return bool(_BIOLOGIC_ASCII_BANNER.match(handle.readline(64).strip()))


def find_biologic_mpt_header_line(text: str) -> int:
    """Find the column header row in BioLogic EC-Lab text exports."""
    lines = text.splitlines()
    for idx, line in enumerate(lines[:200]):
        lower = line.lower()
        if "time/s" in lower and ("ewe/v" in lower or "i/ma" in lower or "i/a" in lower):
            return idx

    for line in lines[:50]:
        match = re.search(r"nb\s+header\s+lines\s*[:=]\s*(\d+)", line, flags=re.IGNORECASE)
        if not match:
            continue
        header_count = int(match.group(1))
        for candidate in range(max(0, header_count - 3), min(len(lines), header_count + 3)):
            lower = lines[candidate].lower()
            if "time" in lower and ("ewe" in lower or "ecell" in lower or "\ti/" in lower):
                return candidate
        return max(0, min(header_count - 1, len(lines) - 1))

    return find_header_line(text)


def find_header_line(text: str) -> int:
    """Find the likely header line in text exports with optional preambles."""
    lines = text.splitlines()
    if not lines:
        return 0
    header_tokens = (
        "time",
        "test",
        "voltage",
        "current",
        "cycle",
        "step",
        "date",
        "capacity",
        "energy",
        "电压",
        "电流",
        "时间",
    )
    section_header = _data_section_header_index(lines, header_tokens)
    if section_header is not None:
        return section_header

    best_idx = 0
    best_score = -1
    for idx, line in enumerate(lines[:200]):
        stripped = line.strip()
        if not stripped:
            continue
        if _looks_like_section_marker(stripped):
            continue
        lower = line.lower()
        if "~time[h]" in lower and "u[v]" in lower and "i[a]" in lower:
            return idx
        if "time stamp" in lower and "step time" in lower and "voltage" in lower and "current" in lower:
            return idx
        delimiter = infer_delimiter(line)
        score = _header_token_score(line, delimiter, header_tokens)
        if delimiter != " ":
            score += line.count(delimiter)
        if score > best_score:
            best_score = score
            best_idx = idx
    return best_idx


def _data_section_header_index(lines: list[str], header_tokens: tuple[str, ...]) -> int | None:
    for idx, line in enumerate(lines[:500]):
        if line.strip().lower() != "[data]":
            continue
        for candidate in range(idx + 1, min(len(lines), idx + 20)):
            stripped = lines[candidate].strip()
            if not stripped or _looks_like_section_marker(stripped):
                continue
            delimiter = infer_delimiter(lines[candidate])
            if _header_token_score(lines[candidate], delimiter, header_tokens) >= 3:
                return candidate
    return None


def _looks_like_section_marker(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("[") and stripped.endswith("]")


def _header_token_score(line: str, delimiter: str, header_tokens: tuple[str, ...]) -> int:
    try:
        cells = [c.strip().lower() for c in next(csv.reader([line], delimiter=delimiter))]
    except csv.Error:
        return 0
    return sum(1 for cell in cells for token in header_tokens if token in cell)


def write_dataframe(df: pl.DataFrame, path: str | Path, *, fmt: str | None = None) -> None:
    path = Path(path)
    output_format = (fmt or format_from_suffix(path)).lower()
    if output_format == "csv":
        _atomic_write(path, lambda tmp_path: df.write_csv(tmp_path))
    elif output_format == "parquet":
        _atomic_write(path, lambda tmp_path: df.write_parquet(tmp_path))
    else:
        raise UnsupportedFormatError(f"Unsupported output format: {fmt}")


def write_json(path: str | Path, data: Any) -> None:
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    _atomic_write_text(Path(path), text)


def write_jsonl(path: str | Path, records: list[dict[str, Any]]) -> None:
    text = "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records)
    _atomic_write_text(Path(path), text)


def _atomic_write_text(path: Path, text: str) -> None:
    def writer(tmp_path: Path) -> None:
        tmp_path.write_text(text, encoding="utf-8")

    _atomic_write(path, writer)


def _atomic_write(path: Path, writer: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            delete=False, dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
        ) as handle:
            temp_name = handle.name
        temp_path = Path(temp_name)
        writer(temp_path)
        with temp_path.open("r+b") as handle:
            os.fsync(handle.fileno())
        temp_path.replace(path)
    finally:
        if temp_name is not None:
            temp_path = Path(temp_name)
            if temp_path.exists():
                temp_path.unlink()


def read_bds_like(path: str | Path) -> pl.DataFrame:
    path = Path(path)
    if ".parquet" in "".join(path.suffixes).lower():
        return pl.read_parquet(path)
    if path.suffix.lower() in {".xlsx", ".xls"}:
        return read_excel(path)
    return pl.read_csv(path, null_values=["", "NaN", "nan"])


def read_bdf_like(path: str | Path) -> pl.DataFrame:
    return read_bds_like(path)


def format_from_suffix(path: Path) -> str:
    suffixes = "".join(path.suffixes).lower()
    if suffixes.endswith(".parquet"):
        return "parquet"
    return "csv"


def cleaned_column_names(df: pl.DataFrame) -> pl.DataFrame:
    rename = {col: re.sub(r"[\t\"]+", "", str(col)).strip() for col in df.columns}
    rename = {old: new for old, new in rename.items() if old != new}
    return df.rename(rename) if rename else df


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value).lower())
