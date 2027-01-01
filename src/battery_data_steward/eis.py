"""EIS table normalization helpers."""

from __future__ import annotations

import hashlib
import math
import re
import warnings
from pathlib import Path
from typing import Any

import polars as pl

from .exceptions import ConversionError
from .io import is_biologic_ascii, read_table_with_metadata, write_dataframe
from .reports import ValidationIssue, ValidationReport

EIS_SCHEMA_VERSION = "eis-2026-05"
EIS_REQUIRED_COLUMNS = ("Frequency_Hz", "Zre_exp_Ohm", "Zim_exp_Ohm")
EIS_GENERATED_COLUMNS = (*EIS_REQUIRED_COLUMNS, "-Zim_exp_Ohm", "Phase_exp_deg")
_POLAR_IMPEDANCE_OHM = "Impedance/Ohm"
_PRIMED_REAL_COLUMN = "impedance' (\u03a9)"
_PRIMED_IMAGINARY_COLUMN = "impedance'' (\u03a9)"

_EC_LAB_GEIS_IMPEDANCE = ("Re(Z)/Ohm", "-Im(Z)/Ohm", "|Z|/Ohm", "Phase(Z)/deg")
_EC_LAB_GEIS_MONITORING = ("time/s", "<Ewe>/V", "<I>/mA")
_ELECTRIC_REAL_COLUMN = "RealElectricImpedance"
# The DLR publisher export omits the first letter of "imaginary".
_ELECTRIC_IMAGINARY_COLUMNS = ("ImaginaryElectricImpedance", "maginaryElectricImpedance")

#: Frequency units a caller may declare for a column whose header names none.
FREQUENCY_UNITS = {"Hz": 1.0, "kHz": 1e3, "MHz": 1e6, "mHz": 1e-3}
#: Impedance units a caller may declare; values are multiplied by the factor to give ohm.
IMPEDANCE_UNITS = {"Ohm": 1.0, "mOhm": 1e-3, "kOhm": 1e3}
#: Area-specific impedance units; values are multiplied by the factor and divided by the electrode area.
AREA_IMPEDANCE_UNITS = {"Ohm*cm2": 1.0, "mOhm*cm2": 1e-3, "kOhm*cm2": 1e3}


class _Units:
    """Declared source units, checked once, with their factors to Hz and ohm."""

    def __init__(
        self,
        frequency_unit: str | None,
        impedance_unit: str | None,
        electrode_area_cm2: float | None,
    ) -> None:
        if frequency_unit is not None and frequency_unit not in FREQUENCY_UNITS:
            raise ConversionError(f"frequency_unit must be one of {', '.join(FREQUENCY_UNITS)}.")
        self.frequency = frequency_unit
        self.frequency_factor = FREQUENCY_UNITS[frequency_unit] if frequency_unit else 1.0
        self.impedance = None if impedance_unit is None else _impedance_unit_key(impedance_unit)
        self.area = electrode_area_cm2
        self.impedance_factor = 1.0
        if self.impedance is None:
            if electrode_area_cm2 is not None:
                raise ConversionError(
                    "electrode_area_cm2 is used only with an area-specific impedance_unit such as Ohm*cm2."
                )
        elif self.impedance in IMPEDANCE_UNITS:
            if electrode_area_cm2 is not None:
                raise ConversionError(
                    "electrode_area_cm2 is used only with an area-specific impedance_unit such as Ohm*cm2."
                )
            self.impedance_factor = IMPEDANCE_UNITS[self.impedance]
        elif self.impedance in AREA_IMPEDANCE_UNITS:
            if electrode_area_cm2 is None or not math.isfinite(electrode_area_cm2) or electrode_area_cm2 <= 0:
                raise ConversionError(
                    f"Impedance in {self.impedance} needs a positive electrode_area_cm2 to be given in ohm."
                )
            self.impedance_factor = AREA_IMPEDANCE_UNITS[self.impedance] / electrode_area_cm2
        else:
            known = ", ".join((*IMPEDANCE_UNITS, *AREA_IMPEDANCE_UNITS))
            raise ConversionError(f"impedance_unit must be one of {known}.")

    def frequency_source(self, column: str) -> tuple[str, str]:
        """Return the frequency unit and where it comes from; refuse a declaration the header contradicts."""
        if _slug(column).endswith("hz"):
            if self.frequency not in (None, "Hz"):
                raise ConversionError(
                    f"The frequency column {column!r} is labelled in Hz, but {self.frequency} was declared."
                )
            return "Hz", "header"
        if self.frequency is not None:
            return self.frequency, "declared"
        return "Hz", "assumed"

    def impedance_source(self, *columns: str) -> tuple[str, str]:
        """Return the impedance unit and where it comes from; refuse a declaration the header contradicts."""
        # the capital omega and the ohm sign look alike and have the same lower case
        if any("ohm" in _slug(column.lower().replace("\u03c9", "ohm")) for column in columns):
            if self.impedance not in (None, "Ohm"):
                labelled = ", ".join(repr(column) for column in columns)
                raise ConversionError(
                    f"The impedance columns {labelled} are labelled in ohm, but {self.impedance} was declared."
                )
            return "Ohm", "header"
        if self.impedance is not None:
            return self.impedance, "declared"
        return "Ohm", "assumed"

    def details(self, column: str, impedance_columns: tuple[str, ...]) -> dict[str, Any]:
        frequency, frequency_source = self.frequency_source(column)
        impedance, impedance_source = self.impedance_source(*impedance_columns)
        record: dict[str, Any] = {
            "frequency_unit": frequency,
            "frequency_unit_source": frequency_source,
            "frequency_factor_to_hz": self.frequency_factor if frequency_source == "declared" else 1.0,
            "impedance_unit": impedance,
            "impedance_unit_source": impedance_source,
            "impedance_factor_to_ohm": self.impedance_factor if impedance_source == "declared" else 1.0,
        }
        if impedance in AREA_IMPEDANCE_UNITS:
            record["electrode_area_cm2"] = self.area
        return record


def _impedance_unit_key(unit: str) -> str:
    text = str(unit).strip().replace("\u03a9", "Ohm").replace("\u00b2", "2").replace("^2", "2")
    for separator in ("\u00b7", ".", " ", "\u00d7"):
        text = text.replace(separator, "*")
    text = re.sub(r"\*+", "*", text)
    for key in (*IMPEDANCE_UNITS, *AREA_IMPEDANCE_UNITS):
        if text.lower() == key.lower():
            return key
    return text


def _source_message(details: dict[str, Any]) -> str:
    columns = details["columns"]
    made = details.get("generated", {})

    def made_by(role: str) -> str:
        return f" ({made[role]['how']})" if role in made else ""

    parts = [
        f"frequency from {columns['frequency']!r}{made_by('frequency')} in {details['frequency_unit']} "
        f"({details['frequency_unit_source']})"
    ]
    if details["form"] == "polar":
        parts.append(
            f"magnitude {columns['magnitude']!r} and phase {columns['phase']!r} in "
            f"{details['phase_unit']} ({details['phase_unit_source']}) converted to real and imaginary parts"
            + ("; the phase values were negated" if "phase_stored_as" in details else "")
        )
    else:
        stored = details["imaginary_stored_as"]
        if columns["real"] == columns["imaginary"] and {"real", "imaginary"} <= set(made):
            read = f"real and imaginary parts from the complex values in {columns['real']!r}"
        else:
            read = (
                f"real part from {columns['real']!r}{made_by('real')}, imaginary part from "
                f"{columns['imaginary']!r}{made_by('imaginary')}"
            )
        parts.append(
            f"{read} stored as {stored}" + ("; its values were negated" if stored == "-Im(Z)" else "")
        )
    parts.append(f"impedance in {details['impedance_unit']} ({details['impedance_unit_source']})")
    if details["frequency_factor_to_hz"] != 1.0:
        parts.append(f"frequency multiplied by {details['frequency_factor_to_hz']:g} to give Hz")
    if details["impedance_factor_to_ohm"] != 1.0:
        how = f"multiplied by {details['impedance_factor_to_ohm']:g}"
        if "electrode_area_cm2" in details:
            how += f" (divided by the electrode area {details['electrode_area_cm2']:g} cm2)"
        parts.append(f"impedance {how} to give ohm")
    return "EIS source: " + "; ".join(parts) + "."


#: How BDS made a column of its EIS table: ``read`` (the file's values as they are), ``converted`` (the file's values
#: multiplied by a unit factor, or negated to undo a stored sign), ``looked_up`` (values a lookup table gives for an
#: identifier column), ``parsed`` (a part of another column's values, such as the real part of a complex value),
#: ``computed`` (calculated from other quantities). The first four carry the measured values; ``computed`` derives.
OUTPUT_KINDS = ("read", "converted", "looked_up", "parsed", "computed")


def _from_file(
    column: str, generated: dict[str, dict[str, str]], factor: float, unit: str, negated: bool = False
) -> dict[str, Any]:
    """How a BDS column taken from one column of the file was made."""
    made = generated.get(column)
    if made is not None:
        kind = "looked_up" if "looked up" in made["how"] else "parsed"
        steps = [made["how"]]
        source = made["from"]
    else:
        kind, steps, source = "read", [], column
    if negated:
        steps.append("negated (the file stores -Im(Z))")
    if factor != 1.0:
        steps.append(f"multiplied by {factor:g} to give {unit}")
    if kind == "read" and steps:
        kind = "converted"
    return {"from": [source], "kind": kind, "how": "; ".join(steps) if steps else "as recorded"}


def _cartesian_outputs(
    roles: dict[str, str], details: dict[str, Any], generated: dict[str, dict[str, str]]
) -> dict[str, dict[str, Any]]:
    f_factor, z_factor = details["frequency_factor_to_hz"], details["impedance_factor_to_ohm"]
    negated = details["imaginary_stored_as"] == "-Im(Z)"
    return {
        "Frequency_Hz": _from_file(roles["frequency"], generated, f_factor, "Hz"),
        "Zre_exp_Ohm": _from_file(roles["real"], generated, z_factor, "ohm"),
        "Zim_exp_Ohm": _from_file(roles["imaginary"], generated, z_factor, "ohm", negated=negated),
        "-Zim_exp_Ohm": {"from": ["Zim_exp_Ohm"], "kind": "computed", "how": "-Zim_exp_Ohm"},
        "Phase_exp_deg": {
            "from": ["Zre_exp_Ohm", "Zim_exp_Ohm"],
            "kind": "computed",
            "how": "atan2(Zim_exp_Ohm, Zre_exp_Ohm), in degrees",
        },
    }


def _polar_outputs(
    roles: dict[str, str], details: dict[str, Any], generated: dict[str, dict[str, str]]
) -> dict[str, dict[str, Any]]:
    magnitude = _source_columns({"magnitude": roles["magnitude"]}, generated)["magnitude"]
    phase = _source_columns({"phase": roles["phase"]}, generated)["phase"]
    radians = details["phase_unit"] == "rad"
    negated = "phase_stored_as" in details
    how = "converted from radians to degrees" if radians else "as recorded, in degrees"
    if negated:
        how = "sign reversed, " + ("converted from radians to degrees" if radians else "in degrees")
    return {
        "Frequency_Hz": _from_file(roles["frequency"], generated, details["frequency_factor_to_hz"], "Hz"),
        "Zre_exp_Ohm": {"from": [magnitude, phase], "kind": "computed", "how": "|Z| cos(phase)"},
        "Zim_exp_Ohm": {"from": [magnitude, phase], "kind": "computed", "how": "|Z| sin(phase)"},
        "-Zim_exp_Ohm": {"from": ["Zim_exp_Ohm"], "kind": "computed", "how": "-Zim_exp_Ohm"},
        "Phase_exp_deg": {
            "from": [phase],
            "kind": "converted" if radians or negated else "read",
            "how": how,
        },
    }


def _source_columns(roles: dict[str, str], generated: dict[str, dict[str, str]]) -> dict[str, str]:
    """The file's column behind each role: the column BDS read, or the one it generated that column from."""
    return {role: generated.get(column, {}).get("from", column) for role, column in roles.items()}


def _unit_header(column: str, generated: dict[str, dict[str, str]]) -> str:
    """The header whose name may state the unit of ``column``: the file's own, not the name BDS gave it."""
    return generated.get(column, {}).get("unit_header", column)


def _unit_headers(columns: tuple[str, ...], generated: dict[str, dict[str, str]]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(_unit_header(column, generated) for column in columns))


def _generated_details(roles: dict[str, str], generated: dict[str, dict[str, str]]) -> dict[str, Any]:
    """How BDS made each column it read from another column of the file, keyed by role."""
    made = {
        role: {"column": column, "from": generated[column]["from"], "how": generated[column]["how"]}
        for role, column in roles.items()
        if column in generated
    }
    return {"generated": made} if made else {}


def read_eis(
    path: str | Path,
    *,
    sheet: str | int | None = None,
    phase_unit: str | None = None,
    frequency_unit: str | None = None,
    impedance_unit: str | None = None,
    electrode_area_cm2: float | None = None,
) -> pl.DataFrame:
    """Read CSV/Excel-like EIS data into an eisfit-compatible table.

    ``frequency_unit`` and ``impedance_unit`` declare the units of columns whose headers
    name none (``Frequency``, ``Zre``); a header that names a different unit is refused.
    Area-specific impedance (``Ohm*cm2``) is divided by ``electrode_area_cm2``.
    """
    return _read_eis(
        Path(path),
        sheet=sheet,
        phase_unit=phase_unit,
        units=_Units(frequency_unit, impedance_unit, electrode_area_cm2),
        notes=[],
    )


def _read_eis(
    input_path: Path,
    *,
    sheet: str | int | None,
    phase_unit: str | None,
    units: _Units,
    notes: list[ValidationIssue],
    report_monitoring: bool = False,
) -> pl.DataFrame:
    result = read_table_with_metadata(input_path, options={"sheet": sheet, "excel_sheets": "eis"})
    if result.metadata.get("eis_source_label") == "Smooth samples":
        notes.append(
            ValidationIssue(
                "info",
                "eis-source-processing",
                "The source file labels this spectrum as smoothed samples.",
                details={"source_label": result.metadata["eis_source_label"]},
            )
        )
    if thd := result.metadata.get("eis_thd_source_lines"):
        notes.append(
            ValidationIssue(
                "info",
                "eis-thd-section",
                f"Source lines {thd[0]} to {thd[1]} hold harmonic distortion records (THD-data), not impedance; "
                "they are not part of this spectrum.",
                details={"source_lines": thd},
            )
        )
    for key in ("empty_rows_skipped", "repeated_headers_skipped"):
        count = result.metadata.get(key, 0)
        if count:
            warnings.warn(f"EIS input cleanup: {key}={count}.", UserWarning, stacklevel=3)
    raw = result.data
    monitoring = _ec_lab_geis_monitoring_mask(input_path, raw)
    if monitoring is not None:
        monitor_rows = monitoring.arg_true().to_list()
        spectrum_rows = (~monitoring).arg_true().to_list()
        message = (
            f"Separated {len(monitor_rows)} EC-Lab GEIS monitoring row(s) from the measured spectrum. "
            "Read them with read_eis_monitoring()."
        )
        if report_monitoring:
            with input_path.open("rb") as source:
                digest = hashlib.file_digest(source, "sha256").hexdigest()
            notes.append(
                ValidationIssue(
                    "info",
                    "eis-ec-lab-monitoring",
                    message,
                    details={
                        "input_sha256": digest,
                        "monitoring_rows": len(monitor_rows),
                        "row_numbering": "zero-based inclusive ranges in the parsed source table",
                        "monitoring_source_ranges": _row_ranges(monitor_rows),
                        "spectrum_source_ranges": _row_ranges(spectrum_rows),
                    },
                )
            )
        else:
            warnings.warn(message, UserWarning, stacklevel=3)
        raw = raw.filter(~monitoring)
    raw = _separate_digatron_messages(raw, notes, report=report_monitoring)
    generated: dict[str, dict[str, str]] = {}
    raw = _add_frequency_values_from_sibling(input_path, raw, notes, generated)
    return _normalize_eis_frame(raw, phase_unit=phase_unit, units=units, notes=notes, generated=generated)


def _ec_lab_geis_monitoring_mask(path: Path, raw: pl.DataFrame) -> pl.Series | None:
    """Recognize the native GEIS layout that records electrical samples without a frequency."""
    columns = ("freq/Hz", *_EC_LAB_GEIS_IMPEDANCE, *_EC_LAB_GEIS_MONITORING)
    binary = path.suffix.lower() == ".mpr"
    if not (binary or is_biologic_ascii(path)) or not set(columns).issubset(raw.columns):
        return None
    numeric = raw.select(pl.col(columns).cast(pl.Float64, strict=False))
    frequency = numeric["freq/Hz"]
    zero = frequency == 0
    if not zero.any() or not (frequency > 0).any():
        return None
    if not binary:
        with path.open("rb") as source:
            if source.readline().strip().lower() != b"ec-lab ascii file":
                return None
            if not any(
                line.strip().lower() == b"galvano electrochemical impedance spectroscopy"
                for line in (source.readline() for _ in range(6))
            ):
                return None
    valid_frequencies = (frequency.is_finite() & (frequency >= 0)).fill_null(False)
    impedance = pl.col(_EC_LAB_GEIS_IMPEDANCE)
    valid_monitoring = numeric.select(
        pl.all_horizontal(impedance.eq(0), pl.col(_EC_LAB_GEIS_MONITORING).is_finite())
        .fill_null(False)
        .alias("valid")
    )["valid"]
    if not valid_frequencies.all() or not valid_monitoring.filter(zero.fill_null(False)).all():
        return None
    return zero


_DIGATRON_EIS = ("Status", "ActFreq", "Zreal1", "Zimg1")


def _separate_digatron_messages(
    raw: pl.DataFrame, notes: list[ValidationIssue], *, report: bool
) -> pl.DataFrame:
    """Leave out the message records (Status MSG) of a Digatron EIS export, which hold no frequency or impedance,
    and record which rows they were."""
    if not set(_DIGATRON_EIS).issubset(raw.columns):
        return raw
    empty = pl.all_horizontal(pl.col(_DIGATRON_EIS[1:]).cast(pl.String).str.strip_chars().fill_null("") == "")
    messages = raw.select(
        (pl.col("Status").cast(pl.String).str.strip_chars() == "MSG").fill_null(False) & empty
    )
    mask = messages.to_series()
    if not mask.any():
        return raw
    rows = mask.arg_true().to_list()
    message = (
        f"Left out {len(rows)} Digatron message record(s) (Status MSG), which hold no frequency or impedance."
    )
    if not report:
        warnings.warn(message, UserWarning, stacklevel=4)
    notes.append(
        ValidationIssue(
            "info",
            "eis-digatron-messages",
            message,
            details={
                "message_rows": len(rows),
                "message_source_ranges": _row_ranges(rows),
                "row_numbering": "zero-based inclusive ranges in the parsed source table",
            },
        )
    )
    return raw.filter(~mask)


def _row_ranges(rows: list[int]) -> list[list[int]]:
    spans: list[list[int]] = []
    for row in rows:
        if spans and row == spans[-1][1] + 1:
            spans[-1][1] = row
        else:
            spans.append([row, row])
    return spans


def read_eis_monitoring(path: Path) -> pl.DataFrame:
    """Return original GEIS monitoring columns in source order, with a zero-based source row index."""
    raw = read_table_with_metadata(path, options={"excel_sheets": "eis"}).data
    monitoring = _ec_lab_geis_monitoring_mask(path, raw)
    if monitoring is None:
        return pl.DataFrame()
    return raw.with_row_index("source_row_index").filter(monitoring)


def convert_eis(
    input_path: str | Path,
    output_path: str | Path,
    *,
    format: str = "csv",
    sheet: str | int | None = None,
    phase_unit: str | None = None,
    frequency_unit: str | None = None,
    impedance_unit: str | None = None,
    electrode_area_cm2: float | None = None,
) -> ValidationReport:
    """Convert an EIS file into the package EIS standard table.

    The report records, as ``info`` issues with structured ``details``, how the table was
    read (``eis-source``: columns, units, imaginary sign) and any second file it depends
    on (``eis-frequency-lookup``: name and SHA-256 of a ``frequencies.csv`` lookup).
    """
    units = _Units(frequency_unit, impedance_unit, electrode_area_cm2)
    notes: list[ValidationIssue] = []
    with warnings.catch_warnings(record=True) as notices:
        warnings.simplefilter("always", UserWarning)
        df = _read_eis(
            Path(input_path),
            sheet=sheet,
            phase_unit=phase_unit,
            units=units,
            notes=notes,
            report_monitoring=True,
        )
    report = validate_eis(df)
    report.issues.extend(notes)
    report.issues.extend(
        ValidationIssue("warning", "eis-normalization-notice", str(notice.message)) for notice in notices
    )
    if not report.valid:
        raise ConversionError(
            "EIS validation failed: "
            + "; ".join(issue.message for issue in report.issues if issue.level == "error")
        )
    write_dataframe(df, output_path, fmt=format)
    return report


def validate_eis(df: pl.DataFrame, *, schema_version: str = EIS_SCHEMA_VERSION) -> ValidationReport:
    issues: list[ValidationIssue] = []
    if schema_version != EIS_SCHEMA_VERSION:
        issues.append(
            ValidationIssue(
                "error", "unsupported-eis-schema-version", f"Unsupported EIS schema version {schema_version}."
            )
        )
    if df.is_empty():
        issues.append(ValidationIssue("error", "empty-eis-dataframe", "EIS dataframe has no rows."))
    for column in EIS_REQUIRED_COLUMNS:
        if column not in df.columns:
            issues.append(
                ValidationIssue(
                    "error",
                    "missing-required-eis-column",
                    f"Missing required EIS column {column}.",
                    column,
                )
            )

    for column in EIS_REQUIRED_COLUMNS:
        if column not in df.columns:
            continue
        values = df[column].cast(pl.Float64, strict=False).to_list()
        invalid = sum(value is None or not math.isfinite(float(value)) for value in values)
        if invalid:
            issues.append(
                ValidationIssue(
                    "error",
                    "invalid-eis-numeric-values",
                    f"{column} has {invalid} null or non-finite values.",
                    column,
                )
            )

    if "Frequency_Hz" in df.columns:
        values = df["Frequency_Hz"].cast(pl.Float64, strict=False).to_list()
        non_positive = sum(
            value is not None and math.isfinite(float(value)) and float(value) <= 0 for value in values
        )
        if non_positive:
            issues.append(
                ValidationIssue(
                    "error",
                    "non-positive-eis-frequency",
                    f"Frequency_Hz has {non_positive} non-positive values.",
                    "Frequency_Hz",
                )
            )

    return ValidationReport(
        valid=not any(issue.level == "error" for issue in issues),
        schema_version=schema_version,
        rows=df.height,
        columns=list(df.columns),
        issues=issues,
    )


def normalize_eis_frame(
    raw: pl.DataFrame,
    *,
    phase_unit: str | None = None,
    frequency_unit: str | None = None,
    impedance_unit: str | None = None,
    electrode_area_cm2: float | None = None,
) -> pl.DataFrame:
    """Normalize a raw EIS table; see :func:`read_eis` for the declared units."""
    return _normalize_eis_frame(
        raw,
        phase_unit=phase_unit,
        units=_Units(frequency_unit, impedance_unit, electrode_area_cm2),
        notes=[],
    )


def _normalize_eis_frame(
    raw: pl.DataFrame,
    *,
    phase_unit: str | None,
    units: _Units,
    notes: list[ValidationIssue],
    generated: dict[str, dict[str, str]] | None = None,
) -> pl.DataFrame:
    """``generated`` names the columns BDS added to ``raw`` from the file's own columns (a frequency looked up
    in ``frequencies.csv``, the parts of a complex impedance), with the column each came from; the ``eis-source``
    record then names the file's columns, not BDS's."""
    generated = {} if generated is None else generated
    if phase_unit not in {None, "deg", "rad"}:
        raise ConversionError("phase_unit must be deg or rad.")
    raw = _clean_columns(raw)
    for column in raw.columns:
        if "ohm" in column.lower() and raw[column].dtype.is_temporal():
            raise ConversionError(
                f"Column {column!r} holds dates or times, not numbers: a spreadsheet program converted the "
                "instrument's values. Read the original file."
            )
    nonempty = (
        pl.any_horizontal(
            [
                pl.col(column).cast(pl.String, strict=False).str.strip_chars().fill_null("") != ""
                for column in raw.columns
            ]
        )
        if raw.columns
        else pl.lit(False)
    )
    filtered = raw.filter(nonempty)
    if filtered.height != raw.height:
        warnings.warn(
            f"Skipped {raw.height - filtered.height} entirely empty EIS table rows.",
            UserWarning,
            stacklevel=2,
        )
    raw = filtered
    raw = _expand_complex_impedance_column(raw, generated)
    freq_col = _find_column(
        raw.columns,
        (
            "Frequency_Hz",
            "Frequency (Hz)",
            "Frequency(Hz)",
            "Frequency/Hz",
            "EISFreq[Hz]",
            "Frequency_Hz",
            "Frequency",
            "Data: Frequency",
            "Fit: Frequency",
            "freq/Hz",
            "freq",
            "Freq",
            "ActFreq",  # Digatron EIS export: the measured frequency (SetFreq is the requested one)
        ),
    )
    zmod_col = _find_column(
        raw.columns,
        (
            "Zmod",
            "Zmod_Ohm",
            "Zmod (Ohm)",
            "|Z|",
            "|Z|/Ohm",
            "|Z| (Ohm)",
            "Magnitude",
            "Magnitude_Ohm",
            _POLAR_IMPEDANCE_OHM,
            "Mod(Z)",
        ),
    )
    phase_col = _find_column(
        raw.columns,
        (
            "Zphase_deg",
            "Phase(deg)",
            "Phase (deg)",
            "Phase_exp_deg",
            "Phase(rad)",
            "Phase (rad)",
            "Phase_rad",
            "Zphase_rad",
            "Zphz",
            "Zphase",
            "Phase",
        ),
    )
    zre_col = _find_column(
        raw.columns,
        (
            "Zre_exp_Ohm",
            "Zreal_Ohm",
            "Zreal",
            "Zre",
            "Zre[Ohm]",
            "Z'",
            "Data: Z'",
            "Fit: Z'",
            "Re(Z)/Ohm",
            "Re(Z)",
            "impedance_R/Ohm",
            "impedance_R",
            "R(ohm)",
            "Z1 /Ohm",
            "Z1",
            "Real_Ohm",
            "Zreal1",  # Digatron EIS export
            "WE.Z' (\u03a9)",  # Autolab NOVA export
            _ELECTRIC_REAL_COLUMN,
            _PRIMED_REAL_COLUMN,
        ),
    )
    zim_col = _find_column(
        raw.columns,
        (
            "Zim_exp_Ohm",
            "Zimag_Ohm",
            "Zimag",
            "Zim",
            "Zim[Ohm]",
            "Z''",
            "Data: Z''",
            "Fit: Z''",
            "Im(Z)/Ohm",
            "Im(Z)",
            "-Im(Z)/Ohm",
            "-Im(Z)",
            "impedance_I/Ohm",
            "impedance_I",
            "X(ohm)",
            "Z2 /Ohm",
            "Z2",
            "Imag_Ohm",
            "Zimg1",  # Digatron EIS export: Im(Z), positive where the cell is inductive
            "Zimg",  # Arbin MITS Pro ACIM export: Im(Z), with Zreal beside Zmod and Zphz
            'WE.-Z" (\u03a9)',  # Autolab NOVA export
            *_ELECTRIC_IMAGINARY_COLUMNS,
            _PRIMED_IMAGINARY_COLUMN,
        ),
    )
    if freq_col is None or zre_col is None or zim_col is None:
        if freq_col is not None and zmod_col is not None and phase_col is not None:
            return _normalize_eis_magnitude_phase_frame(
                raw,
                freq_col,
                zmod_col,
                phase_col,
                phase_unit=phase_unit,
                units=units,
                notes=notes,
                generated=generated,
            )
        if freq_col is None and "FREQUENCY_ID" in raw.columns:
            raise ConversionError(
                "The EIS table gives FREQUENCY_ID without frequency values, and no frequencies.csv "
                "with FREQUENCY_ID and FREQUENCY_VALUE was found beside it."
            )
        raise ConversionError(
            "Could not infer EIS frequency, real impedance, and imaginary impedance columns. "
            f"Raw columns: {raw.columns}"
        )

    roles = {"frequency": freq_col, "real": zre_col, "imaginary": zim_col}
    details = {
        "form": "cartesian",
        "columns": _source_columns(roles, generated),
        "imaginary_stored_as": "Im(Z)"
        if zim_col in generated
        else "-Im(Z)"
        if _is_negative_imaginary_column(zim_col)
        else "Im(Z)",
        **units.details(_unit_header(freq_col, generated), _unit_headers((zre_col, zim_col), generated)),
        **_generated_details(roles, generated),
    }
    f_factor = details["frequency_factor_to_hz"]
    z_factor = details["impedance_factor_to_ohm"]
    freq = [None if value is None else value * f_factor for value in _float_values(raw[freq_col])]
    zre = [None if value is None else value * z_factor for value in _float_values(raw[zre_col])]
    zim = [None if value is None else value * z_factor for value in _float_values(raw[zim_col])]
    if details["imaginary_stored_as"] == "-Im(Z)":
        zim = [None if value is None else -value for value in zim]
    details["outputs"] = _cartesian_outputs(roles, details, generated)

    computed: dict[str, list[float]] = {name: [] for name in EIS_GENERATED_COLUMNS}
    for index, (f_value, zr_value, zi_value) in enumerate(zip(freq, zre, zim, strict=True)):
        if (
            f_value is None
            or zr_value is None
            or zi_value is None
            or not math.isfinite(f_value)
            or not math.isfinite(zr_value)
            or not math.isfinite(zi_value)
            or f_value <= 0
        ):
            raise ConversionError(
                f"Invalid EIS row at parsed table row {index + 1}; no rows were silently discarded."
            )
        computed["Frequency_Hz"].append(f_value)
        computed["Zre_exp_Ohm"].append(zr_value)
        computed["Zim_exp_Ohm"].append(zi_value)
        computed["-Zim_exp_Ohm"].append(-zi_value)
        computed["Phase_exp_deg"].append(math.degrees(math.atan2(zi_value, zr_value)))

    if not computed["Frequency_Hz"]:
        raise ConversionError("No valid EIS rows found after normalization.")
    notes.append(ValidationIssue("info", "eis-source", _source_message(details), details=details))
    return _assemble_eis_frame(computed, raw, used_columns={freq_col, zre_col, zim_col})


def looks_like_eis_columns(columns: list[str]) -> bool:
    slugs = {_slug(column) for column in columns}
    has_freq = any("freq" in slug or "frequency" in slug for slug in slugs)
    if (
        has_freq
        and _slug(_ELECTRIC_REAL_COLUMN) in slugs
        and any(_slug(column) in slugs for column in _ELECTRIC_IMAGINARY_COLUMNS)
    ):
        return True
    primed = {_column_key(_PRIMED_REAL_COLUMN), _column_key(_PRIMED_IMAGINARY_COLUMN)}
    if has_freq and primed <= {_column_key(column) for column in columns}:
        return True
    has_real = any(
        token in slug
        for slug in slugs
        for token in ("zre", "zreal", "rez", "realohm", "impedancer", "roh", "rohm")
    ) or any("z'" in str(column).lower() and "z''" not in str(column).lower() for column in columns)
    has_imag = any(
        token in slug for slug in slugs for token in ("zim", "zimag", "imz", "imagohm", "impedancei", "xohm")
    ) or any("z''" in str(column).lower().replace('"', "''") for column in columns)
    has_magnitude = _slug(_POLAR_IMPEDANCE_OHM) in slugs or any(
        token in slug for slug in slugs for token in ("zmod", "modz", "magnitude")
    )
    has_phase = any(token in slug for slug in slugs for token in ("zphz", "zphase", "phase"))
    return has_freq and ((has_real and has_imag) or (has_magnitude and has_phase))


def _normalize_eis_magnitude_phase_frame(
    raw: pl.DataFrame,
    freq_col: str,
    zmod_col: str,
    phase_col: str,
    *,
    phase_unit: str | None,
    units: _Units,
    notes: list[ValidationIssue],
    generated: dict[str, dict[str, str]] | None = None,
) -> pl.DataFrame:
    generated = {} if generated is None else generated
    roles = {"frequency": freq_col, "magnitude": zmod_col, "phase": phase_col}
    details: dict[str, Any] = {
        "form": "polar",
        "columns": _source_columns(roles, generated),
        **units.details(_unit_header(freq_col, generated), (zmod_col,)),
        **_generated_details(roles, generated),
    }
    f_factor = details["frequency_factor_to_hz"]
    z_factor = details["impedance_factor_to_ohm"]
    freq = [None if value is None else value * f_factor for value in _float_values(raw[freq_col])]
    zmod = [None if value is None else value * z_factor for value in _float_values(raw[zmod_col])]
    phase = _float_values(raw[phase_col])
    if phase_col.strip().startswith(("-", "\u2212")):
        phase = [None if value is None else -value for value in phase]
        details["phase_stored_as"] = "-Phase"
    phase_slug = _slug(phase_col)
    labelled = (
        "deg" if "deg" in phase_slug or "\u00b0" in phase_col else "rad" if "rad" in phase_slug else None
    )
    if phase_unit is not None and labelled is not None and phase_unit != labelled:
        raise ConversionError(
            f"The phase column {phase_col!r} is labelled in {labelled}, but phase_unit={phase_unit!r} was declared."
        )
    if labelled is not None:
        phase_in_degrees = labelled == "deg"
        details["phase_unit_source"] = "header"
    elif phase_unit is not None:
        phase_in_degrees = phase_unit == "deg"
        details["phase_unit_source"] = "declared"
    elif phase_slug in {"zphz", "phase", "zphase"}:
        phase_in_degrees = True
        details["phase_unit_source"] = "assumed"
        warnings.warn(
            "EIS phase unit is unspecified; degrees were assumed. Use phase_unit='rad' for radians or label the phase column explicitly.",
            UserWarning,
            stacklevel=2,
        )
    else:
        raise ConversionError("EIS phase unit is ambiguous; label the column Phase(deg) or Phase(rad).")

    computed: dict[str, list[float]] = {name: [] for name in EIS_GENERATED_COLUMNS}
    for index, (f_value, mag_value, phase_value) in enumerate(zip(freq, zmod, phase, strict=True)):
        if (
            f_value is None
            or mag_value is None
            or phase_value is None
            or not math.isfinite(f_value)
            or not math.isfinite(mag_value)
            or not math.isfinite(phase_value)
            or f_value <= 0
        ):
            raise ConversionError(
                f"Invalid EIS row at parsed table row {index + 1}; no rows were silently discarded."
            )
        angle = math.radians(phase_value) if phase_in_degrees else phase_value
        zre = mag_value * math.cos(angle)
        zim = mag_value * math.sin(angle)
        computed["Frequency_Hz"].append(f_value)
        computed["Zre_exp_Ohm"].append(zre)
        computed["Zim_exp_Ohm"].append(zim)
        computed["-Zim_exp_Ohm"].append(-zim)
        computed["Phase_exp_deg"].append(math.degrees(angle))

    if not computed["Frequency_Hz"]:
        raise ConversionError("No valid EIS rows found after magnitude/phase normalization.")
    details["phase_unit"] = "deg" if phase_in_degrees else "rad"
    details["outputs"] = _polar_outputs(roles, details, generated)
    notes.append(ValidationIssue("info", "eis-source", _source_message(details), details=details))
    return _assemble_eis_frame(computed, raw, used_columns={freq_col, zmod_col, phase_col})


def _assemble_eis_frame(
    computed: dict[str, list[float]], raw: pl.DataFrame, *, used_columns: set[str]
) -> pl.DataFrame:
    """Join the computed impedance columns with every other source column.

    Source columns other than the frequency/impedance inputs are kept unchanged, with their
    parsed types: spectrum identifiers, measurement conditions, instrument and protocol
    fields are part of the record. A source column named like a generated column is
    omitted only when its values equal the generated ones; otherwise it is kept as
    ``raw:<name>`` with a warning. The frequency sort is stable, so rows with the same
    frequency (for example from different spectra) keep their source order.
    """
    df = pl.DataFrame(computed, schema=dict.fromkeys(EIS_GENERATED_COLUMNS, pl.Float64))
    kept: list[pl.Series] = []
    for column in raw.columns:
        if column in used_columns:
            continue
        series = raw[column]
        if column in df.columns:
            if _same_numeric_values(series, df[column]):
                continue
            renamed = f"raw:{column}"
            warnings.warn(
                f"Source column {column!r} differs from the generated {column!r}; kept as {renamed!r}.",
                UserWarning,
                stacklevel=3,
            )
            series = series.alias(renamed)
        kept.append(series)
    return df.hstack(kept).sort("Frequency_Hz", descending=True, maintain_order=True)


def _same_numeric_values(source: pl.Series, generated: pl.Series) -> bool:
    for left, right in zip(_float_values(source), generated.to_list(), strict=True):
        if left is None or right is None or not math.isclose(left, right, rel_tol=1e-9, abs_tol=1e-12):
            return False
    return True


def _add_frequency_values_from_sibling(
    path: Path,
    raw: pl.DataFrame,
    notes: list[ValidationIssue],
    generated: dict[str, dict[str, str]] | None = None,
) -> pl.DataFrame:
    if "Frequency_Hz" in raw.columns or "FREQUENCY_VALUE" in raw.columns:
        return raw
    if "FREQUENCY_ID" not in raw.columns or "IMPEDANCE_VALUE" not in raw.columns:
        return raw
    frequency_path = path.parent / "frequencies.csv"
    if not frequency_path.exists():
        return raw
    frequencies = read_table_with_metadata(frequency_path).data
    if "FREQUENCY_ID" not in frequencies.columns or "FREQUENCY_VALUE" not in frequencies.columns:
        return raw
    mapping = {
        str(key): _parse_float(value)
        for key, value in zip(
            frequencies["FREQUENCY_ID"].to_list(),
            frequencies["FREQUENCY_VALUE"].to_list(),
            strict=False,
        )
    }
    keys = [str(value) for value in raw["FREQUENCY_ID"].to_list()]
    missing = sorted({key for key in keys if mapping.get(key) is None})
    if missing:
        shown = ", ".join(missing[:5]) + (" ..." if len(missing) > 5 else "")
        raise ConversionError(f"{frequency_path.name} gives no frequency value for FREQUENCY_ID {shown}.")
    digest = hashlib.sha256(frequency_path.read_bytes()).hexdigest()
    notes.append(
        ValidationIssue(
            "info",
            "eis-frequency-lookup",
            f"Frequency values were read from {frequency_path.name} beside the impedance file "
            f"(SHA-256 {digest}); the spectra depend on that file as well.",
            details={
                "file": frequency_path.name,
                "path": str(frequency_path),
                "sha256": digest,
                "bytes": frequency_path.stat().st_size,
                "role": "frequency lookup",
            },
        )
    )
    if generated is not None:
        generated["Frequency_Hz"] = {
            "from": "FREQUENCY_ID",
            "how": f"looked up in {frequency_path.name}, column FREQUENCY_VALUE",
            "unit_header": "FREQUENCY_VALUE",
        }
    return raw.with_columns(pl.Series("Frequency_Hz", [mapping[key] for key in keys], dtype=pl.Float64))


def _expand_complex_impedance_column(
    raw: pl.DataFrame, generated: dict[str, dict[str, str]] | None = None
) -> pl.DataFrame:
    if "IMPEDANCE_VALUE" not in raw.columns:
        return raw
    parsed = [_parse_complex(value) for value in raw["IMPEDANCE_VALUE"].to_list()]
    if not any(value is not None for value in parsed):
        return raw
    parts = {
        "Zre_exp_Ohm": ("real", [None if value is None else value.real for value in parsed]),
        "Zim_exp_Ohm": ("imaginary", [None if value is None else value.imag for value in parsed]),
    }
    added = []
    for name, (part, values) in parts.items():
        if name in raw.columns:
            # the file gives this part twice: its own column is kept when the two agree, and the file refused when
            # they do not (BDS cannot tell which representation is right)
            row = _first_disagreement(_float_values(raw[name]), values)
            if row is not None:
                raise ConversionError(
                    f"The file gives the impedance twice, as complex values in 'IMPEDANCE_VALUE' and in {name!r}, "
                    f"and the {part} parts disagree at parsed table row {row + 1}; keep one representation."
                )
            continue
        added.append(pl.Series(name, values, dtype=pl.Float64))
        if generated is not None:
            generated[name] = {
                "from": "IMPEDANCE_VALUE",
                "how": f"the {part} part of each complex value",
                "unit_header": "IMPEDANCE_VALUE",
            }
    return raw.with_columns(added) if added else raw


def _first_disagreement(left: list[float | None], right: list[float | None]) -> int | None:
    """The first row where two columns of numbers differ (a missing value differs from a number), or None."""
    for index, (a, b) in enumerate(zip(left, right, strict=True)):
        if (a is None) != (b is None) or (
            a is not None and b is not None and not math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)
        ):
            return index
    return None


def _clean_columns(df: pl.DataFrame) -> pl.DataFrame:
    rename = {col: str(col).strip().replace("\t", "") for col in df.columns}
    rename = {old: new for old, new in rename.items() if old != new}
    return df.rename(rename) if rename else df


def _find_column(columns: list[str], candidates: tuple[str, ...]) -> str | None:
    exact = {str(column).strip().lower(): column for column in columns}
    for candidate in candidates:
        key = candidate.strip().lower()
        if key in exact:
            return exact[key]
    keys = {_column_key(column): column for column in columns}
    for candidate in candidates:
        key = _column_key(candidate)
        if key in keys:
            return keys[key]
    return None


def _float_values(series: pl.Series) -> list[float | None]:
    values: list[float | None] = []
    for value in series.to_list():
        values.append(_parse_float(value))
    return values


def _parse_float(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).strip().replace(",", ".")
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _parse_complex(value: Any) -> complex | None:
    if value is None:
        return None
    text = str(value).strip().strip("()").replace("i", "j").replace(" ", "").replace("+-", "-")
    try:
        number = complex(text)
    except ValueError:
        return None
    if not math.isfinite(number.real) or not math.isfinite(number.imag):
        return None
    return number


def _is_negative_imaginary_column(column: str) -> bool:
    text = column.strip().lower().replace("\u2212", "-")
    return text.startswith(("-", "we.-")) or "-im" in text or "minus" in text


def _column_key(value: str) -> str:
    """Like ``_slug``, but with the primes: only they tell Z' and Z'' from each other and from the modulus Z."""
    text = str(value).lower().replace("\u2032", "'").replace("\u2033", "''")
    text = text.replace('""', '"').replace('"', "''")  # a quoted CSV header doubles the inch mark
    return re.sub(r"[^a-z0-9']+", "", text)


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value).lower())
