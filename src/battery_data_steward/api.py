"""Public API for conversion, detection, and reading."""

from __future__ import annotations

import json
import logging
from hashlib import file_digest
from itertools import chain, count
from json import JSONDecodeError
from pathlib import Path
from typing import Any

import polars as pl

from .adapters.base import Adapter, AdapterResult
from .adapters.neware import group_neware_record_files
from .adapters.registry import adapter_metadata, all_adapters, detect_adapter, get_adapter
from .adapters.zahner import list_of_same_spectrum
from .archive import batch_sources
from .biologic_runs import RunInputs, discover_biologic_runs
from .eis import convert_eis as _convert_eis
from .eis import read_eis as _read_eis
from .eis import read_eis_monitoring as _read_eis_monitoring
from .eis import validate_eis as _validate_eis
from .exceptions import (
    BatteryDataStewardError,
    ConversionError,
    FileIOError,
    InconsistentSourceError,
    UnsupportedFormatError,
    ValidationFailed,
)
from .export import (
    DATE_TIME_EXPORT_RULE,
    EXPORT_FORMAT_VERSION,
    from_bdf_export_frame,
    iso_date_time_from_unix,
    looks_like_bdf_export_frame,
    looks_like_export_frame,
    normalize_export_target,
    output_suffix_for_target,
    to_export_frame,
    validate_export_frame,
)
from .export import (
    list_export_targets as _list_export_targets,
)
from .io import read_bds_like, write_dataframe, write_json, write_jsonl
from .kind import DataKindResult, summary_table
from .kind import detect_kind as _detect_kind
from .procedure import Procedure
from .procedure import read_procedure as _read_procedure
from .profiles import load_profile, profile_column_map
from .quality import quality_checks
from .reports import ColumnProvenance, ConversionReport, DetectionResult, ValidationIssue, ValidationReport
from .schema import BDS_SCHEMA_VERSION
from .signal_screens import screen_issues
from .time_sampling import apply_time_sampling_policy
from .validation import validate

logger = logging.getLogger(__name__)


def list_supported_formats() -> list[dict[str, object]]:
    return adapter_metadata()


def list_export_targets() -> list[dict[str, str]]:
    return _list_export_targets()


def group_neware_files(paths: list[str | Path]) -> list[dict[str, Any]]:
    """Group NEWARE record exports into complete tests using file content."""
    return group_neware_record_files(paths)


def group_biologic_files(paths: RunInputs) -> list[dict[str, Any]]:
    """Describe the runs and separate measurement streams in EC-Lab exports."""
    return [run.evidence() for run in discover_biologic_runs(paths)]


def read_biologic_run(
    paths: RunInputs,
    *,
    keep_raw: bool = False,
    current_sign: str = "charge-positive",
) -> tuple[pl.DataFrame, ConversionReport]:
    """Read one verified linked time-series run, including per-record source identity."""
    runs = discover_biologic_runs(paths)
    if len(runs) != 1:
        raise ConversionError(
            f"Expected one EC-Lab run, found {len(runs)}. Use group_biologic_files() to select its source files."
        )
    run = runs[0]
    if run.blockers:
        raise ConversionError("Cannot stitch the EC-Lab run. " + " ".join(run.blockers))
    evidence = run.evidence()
    frames = []
    source_reports = []
    common_provenance: list[ColumnProvenance] | None = None
    boundaries = []
    warnings: list[str] = []
    next_index = {"cycle_index": 0, "step_index": 0}
    previous_end: float | None = None
    previous_path: Path | None = None
    previous_start: str | None = None
    row_offset = 0
    for segment in run.segments:
        path = segment.path
        frame, report = read_with_report(
            path,
            cycler="biologic",
            strict=False,
            keep_raw=keep_raw,
            current_sign=current_sign,
            repair_policy="none",
            time_sampling_policy="none",
        )
        if not report.validation.valid or frame.height != report.raw_rows:
            raise ConversionError(
                f"Cannot stitch EC-Lab source {path.name}: normalized data are invalid or source rows were removed."
            )
        start, end = frame["test_time_s"][0], frame["test_time_s"][-1]
        if previous_end is not None:
            if start < previous_end:
                raise ConversionError(
                    f"EC-Lab clocks overlap or reset at {path.name} ({previous_end} s to {start} s). "
                    "Read the techniques separately."
                )
            boundaries.append(
                {
                    "previous_path": str(previous_path),
                    "next_path": str(path),
                    "elapsed_gap_s": start - previous_end,
                }
            )
        if previous_start and segment.technique_started and segment.technique_started < previous_start:
            raise ConversionError(f"EC-Lab technique start dates are out of program order at {path.name}.")
        previous_start = segment.technique_started or previous_start
        previous_end, previous_path = end, path

        with path.open("rb") as raw_file:
            checksum = file_digest(raw_file, "sha256").hexdigest()
        source_reports.append(
            {
                **segment.evidence(),
                "sha256": checksum,
                "output_first_row": row_offset + 1,
                "output_last_row": row_offset + frame.height,
                "first_test_time_s": start,
                "last_test_time_s": end,
                "provenance": [entry.to_dict() for entry in report.provenance],
                "validation": report.validation.to_dict(),
                "warnings": report.warnings,
            }
        )
        if common_provenance is None:
            common_provenance = report.provenance
        else:
            common_provenance = [entry for entry in common_provenance if entry in report.provenance]
        row_offset += frame.height
        warnings.extend(f"{path.name}: {warning}" for warning in report.warnings)

        frame = frame.with_row_index("source_record_index", offset=1).with_columns(
            pl.lit(str(path)).alias("source_file"),
            pl.lit(segment.index, dtype=pl.Int64).alias("source_technique_index"),
        )
        for column, offset in next_index.items():
            if column not in frame.columns:
                continue
            local = frame[column]
            index_map = {value: i for i, value in enumerate(sorted(set(local.drop_nulls())), start=offset)}
            frame = frame.with_columns(
                local.alias(f"source_{column}"),
                pl.Series(column, [index_map.get(value) for value in local], dtype=pl.Int64),
            )
            next_index[column] += len(index_map)
        frames.append(frame)

    result = pl.concat(frames, how="diagonal_relaxed")
    validation = validate(result)
    evidence.update({"sources": source_reports, "boundaries": boundaries})
    if run.settings is not None:
        with run.settings.open("rb") as settings_file:
            evidence["settings_sha256"] = file_digest(settings_file, "sha256").hexdigest()
    provenance = [entry for entry in (common_provenance or []) if entry.column not in next_index]
    provenance.extend(
        [
            ColumnProvenance("source_file", "EC-Lab source path"),
            ColumnProvenance(
                "source_record_index", "EC-Lab data row", transform="one-based within source file"
            ),
            ColumnProvenance("source_technique_index", "EC-Lab linked-technique number"),
        ]
    )
    for column in next_index:
        if column in result.columns:
            provenance.append(
                ColumnProvenance(column, f"source_file|source_{column}", transform="run-unique label")
            )
    return result, ConversionReport(
        input_path=str(run.settings or run.segments[0].path),
        output_path=None,
        cycler="biologic",
        schema_version=BDS_SCHEMA_VERSION,
        rows=result.height,
        columns=result.columns,
        validation=validation,
        warnings=warnings,
        provenance=provenance,
        metadata={"biologic_run": evidence, "output_rows": result.height},
        current_sign=current_sign,
        raw_rows=result.height,
    )


def detect(path: str | Path) -> DetectionResult:
    """Detect the most likely cycler adapter for a source file.

    Parameters
    ----------
    path:
        Raw cycler export or normalized file to inspect.

    Returns
    -------
    DetectionResult
        The selected cycler id, confidence score, reason, and candidate list.
    """
    input_path = Path(path)
    _ensure_input_file(input_path)
    try:
        return detect_adapter(input_path)
    except OSError as exc:
        raise FileIOError(f"Could not inspect {input_path}: {exc}") from exc


def read_procedure(path: str | Path) -> Procedure:
    """Read a tester's procedure file (the programmed steps), not measurement data.

    Supports Maccor procedure XML. Returns a :class:`Procedure` (``to_dict()`` for JSON). See
    ``battery_data_steward.procedure`` for how values are read.
    """
    return _read_procedure(path)


def detect_kind(path: str | Path, *, sheet: str | int | None = None) -> DataKindResult:
    """Detect whether a file is time-series, EIS, unsupported, or unknown."""
    input_path = Path(path)
    _ensure_input_file(input_path)
    return _detect_kind(input_path, sheet=sheet)


def read_eis(
    path: str | Path,
    *,
    sheet: str | int | None = None,
    phase_unit: str | None = None,
    frequency_unit: str | None = None,
    impedance_unit: str | None = None,
    electrode_area_cm2: float | None = None,
) -> pl.DataFrame:
    """Read EIS data into an eisfit-compatible standardized table.

    ``frequency_unit`` (Hz, kHz, MHz, mHz) and ``impedance_unit`` (Ohm, mOhm, kOhm, or the
    area-specific Ohm*cm2, mOhm*cm2, kOhm*cm2 with ``electrode_area_cm2``) declare the
    units of columns whose headers name none; a header that names another unit is refused.
    """
    input_path = Path(path)
    _ensure_input_file(input_path)
    return _read_eis(
        input_path,
        sheet=sheet,
        phase_unit=phase_unit,
        frequency_unit=frequency_unit,
        impedance_unit=impedance_unit,
        electrode_area_cm2=electrode_area_cm2,
    )


def read_eis_monitoring(path: str | Path) -> pl.DataFrame:
    """Read separately recorded EC-Lab GEIS monitoring rows, or an empty frame when absent."""
    input_path = Path(path)
    _ensure_input_file(input_path)
    return _read_eis_monitoring(input_path)


def validate_eis(df: pl.DataFrame) -> ValidationReport:
    """Validate an EIS standardized table."""
    return _validate_eis(df)


def read(
    path: str | Path,
    cycler: str | None = None,
    profile: str | Path | dict[str, Any] | None = None,
    strict: bool = True,
    keep_raw: bool = False,
    current_sign: str = "charge-positive",
    repair_policy: str = "warn",
    time_sampling_policy: str = "warn",
    time_sampling_interval_s: float | None = None,
    time_sampling_interpolation: str = "linear",
    time_sampling_tolerance: float = 0.1,
    time_sampling_max_inserted_rows: int = 100_000,
    detection_threshold: float = 0.1,
    sheet: str | int | None = None,
) -> pl.DataFrame:
    """Read a raw cycler export into a normalized dataframe.

    This is the primary library entry point. Use ``read_with_report`` when
    conversion warnings, provenance, and metadata are needed alongside the
    dataframe.

    Parameters
    ----------
    path:
        Input file path.
    cycler:
        Adapter id such as ``"neware"``, ``"arbin"``, ``"generic"``, or
        ``"auto"``. ``None`` is treated as ``"auto"``.
    profile:
        Optional profile dict or JSON/YAML path used to map custom column names.
    strict:
        Raise ``ValidationFailed`` when the normalized dataframe is invalid.
    keep_raw:
        Preserve unused source columns under ``raw:`` names.
    current_sign:
        ``"charge-positive"``, ``"discharge-positive"``, or ``"preserve"``.
    repair_policy:
        ``"none"``, ``"warn"``, or ``"repair"`` for repairable table issues.
    time_sampling_policy:
        ``"none"``, ``"warn"``, or ``"repair"`` for missing samples on a regular
        ``test_time_s`` grid. The default repairs only when a regular sampling
        interval is detected or explicitly provided.

    Returns
    -------
    polars.DataFrame
        Normalized row-wise time-series table.
    """
    df, _report = read_with_report(
        path,
        cycler=cycler,
        profile=profile,
        strict=strict,
        keep_raw=keep_raw,
        current_sign=current_sign,
        repair_policy=repair_policy,
        time_sampling_policy=time_sampling_policy,
        time_sampling_interval_s=time_sampling_interval_s,
        time_sampling_interpolation=time_sampling_interpolation,
        time_sampling_tolerance=time_sampling_tolerance,
        time_sampling_max_inserted_rows=time_sampling_max_inserted_rows,
        detection_threshold=detection_threshold,
        sheet=sheet,
    )
    return df


def read_with_report(
    path: str | Path,
    cycler: str | None = None,
    profile: str | Path | dict[str, Any] | None = None,
    strict: bool = True,
    keep_raw: bool = False,
    current_sign: str = "charge-positive",
    repair_policy: str = "warn",
    time_sampling_policy: str = "warn",
    time_sampling_interval_s: float | None = None,
    time_sampling_interpolation: str = "linear",
    time_sampling_tolerance: float = 0.1,
    time_sampling_max_inserted_rows: int = 100_000,
    detection_threshold: float = 0.1,
    current_sign_check: str = "none",
    sheet: str | int | None = None,
) -> tuple[pl.DataFrame, ConversionReport]:
    """Read a file and return both normalized data and a conversion report.

    The report includes validation issues, conversion warnings, column
    provenance, source metadata, and the current sign convention used.
    """
    input_path = Path(path)
    _ensure_input_file(input_path)
    try:
        profile_data = _with_export_current_sign(input_path, load_profile(profile))
        options = {
            "sheet": sheet,
            "encoding": profile_data.get("encoding"),
            "allow_headerless": bool(profile_column_map(profile_data)),
            "mdf_channels": profile_data.get("mdf_channels"),
        }
        detection = detect_adapter(input_path)
        if cycler is None or cycler == "auto":
            adapter, result = _auto_process_timeseries(
                input_path,
                detection=detection,
                profile=profile_data,
                strict=strict,
                keep_raw=keep_raw,
                current_sign=current_sign,
                repair_policy=repair_policy,
                detection_threshold=detection_threshold,
                options=options,
            )
        else:
            adapter = get_adapter(cycler, input_path, detection_threshold=detection_threshold)
            result = adapter.process(
                input_path,
                profile=profile_data,
                strict=strict,
                keep_raw=keep_raw,
                current_sign=current_sign,
                repair_policy=repair_policy,
                options=options,
            )
    except BatteryDataStewardError:
        raise
    except OSError as exc:
        raise FileIOError(f"Could not read {input_path}: {exc}") from exc
    except Exception as exc:
        raise ConversionError(f"Could not convert {input_path}: {exc}") from exc

    if summary := summary_table(result.metadata.get("raw_columns") or []):
        raise ConversionError(f"{summary} cannot be used as individual time-series measurements.")

    sampling = apply_time_sampling_policy(
        result.data,
        policy=time_sampling_policy,
        expected_interval_s=time_sampling_interval_s,
        interpolation_method=time_sampling_interpolation,
        tolerance=time_sampling_tolerance,
        max_inserted_rows=time_sampling_max_inserted_rows,
    )
    result.data = sampling.data
    result.warnings.extend(sampling.warnings)
    if sampling.repair_operations:
        repair_operations = list(result.metadata.get("repair_operations", []))
        repair_operations.extend(sampling.repair_operations)
        result.metadata["repair_operations"] = repair_operations
    result.metadata["time_sampling"] = sampling.metadata
    result.metadata["output_rows"] = result.data.height
    checks = quality_checks(
        result.data,
        provenance=result.provenance,
        current_sign=current_sign,
        current_sign_check=current_sign_check,
    )
    result.metadata["current_sign_confidence"] = checks.get("current_sign_confidence")
    result.metadata["current_sign_sanity"] = checks.get("current_sign_sanity")
    result.metadata["semantic_sources"] = checks.get("semantic_sources")
    result.metadata["step_cycle_semantics"] = checks.get("step_cycle_semantics")
    result.metadata["temperature_semantics_confidence"] = checks.get("temperature_semantics_confidence")
    result.metadata["temperature_semantics"] = checks.get("temperature_semantics")
    result.metadata["clock_divergence"] = checks.get("clock_divergence")
    result.metadata["temperature_excursions"] = checks.get("temperature_excursions")
    _extend_quality_warnings(result.warnings, checks)

    validation = validate(result.data, strict=strict)
    validation.issues.extend(_reading_issues(result.metadata))
    validation.issues.extend(sampling.validation_issues)
    validation.issues.extend(_screen_validation_issues(checks))
    if strict and not validation.valid:
        raise ValidationFailed(validation)
    report = ConversionReport(
        input_path=str(input_path),
        output_path=None,
        cycler=adapter.id,
        schema_version=BDS_SCHEMA_VERSION,
        rows=result.data.height,
        columns=list(result.data.columns),
        validation=validation,
        warnings=result.warnings,
        provenance=result.provenance,
        metadata=result.metadata,
        current_sign=current_sign,
        adapter_version=result.metadata.get("adapter_version"),
        support_tier=result.metadata.get("support_tier", "best_effort"),
        evidence_tier=result.metadata.get("evidence_tier", "best-effort"),
        detection_confidence=_candidate_confidence(detection, adapter.id),
        encoding=result.metadata.get("encoding"),
        delimiter=result.metadata.get("delimiter"),
        header_row=result.metadata.get("header_row"),
        sheet_name=result.metadata.get("sheet_name"),
        raw_rows=result.metadata.get("raw_rows"),
        repair_operations=list(result.metadata.get("repair_operations", [])),
        unmapped_columns=list(result.metadata.get("unmapped_columns", [])),
    )
    return result.data, report


def _reading_issues(metadata: dict[str, Any]) -> list[ValidationIssue]:
    """The normaliser's findings about how the file was read (the day/month order of its dates, temperature roles
    taken from header words, other cycle counters), moved from the adapter metadata into the validation issues."""
    return [ValidationIssue(**issue) for issue in metadata.pop("reading_issues", [])]


def convert(
    input_path: str | Path,
    output_path: str | Path,
    format: str = "csv",
    cycler: str | None = None,
    profile: str | Path | dict[str, Any] | None = None,
    metadata: dict[str, Any] | str | Path | None = None,
    strict: bool = True,
    keep_raw: bool = False,
    current_sign: str | None = None,
    repair_policy: str = "warn",
    time_sampling_policy: str = "warn",
    time_sampling_interval_s: float | None = None,
    time_sampling_interpolation: str = "linear",
    time_sampling_tolerance: float = 0.1,
    time_sampling_max_inserted_rows: int = 100_000,
    detection_threshold: float = 0.1,
    current_sign_check: str = "none",
    report_path: str | Path | None = None,
    report_formats: tuple[str, ...] | list[str] | str | None = None,
    write_sidecars: bool = False,
    sheet: str | int | None = None,
    target: str = "bds",
) -> ConversionReport:
    """Convert a raw cycler export and write a normalized CSV or Parquet file.

    Parameters are the same as ``read_with_report`` with additional output,
    metadata, report, and sidecar controls.

    Returns
    -------
    ConversionReport
        Serializable report describing the conversion and validation result.
    """
    if current_sign is None:
        current_sign = (
            "discharge-positive" if normalize_export_target(target) == "pybamm" else "charge-positive"
        )

    df, report = read_with_report(
        input_path,
        cycler=cycler,
        profile=profile,
        strict=strict,
        keep_raw=keep_raw,
        current_sign=current_sign,
        repair_policy=repair_policy,
        time_sampling_policy=time_sampling_policy,
        time_sampling_interval_s=time_sampling_interval_s,
        time_sampling_interpolation=time_sampling_interpolation,
        time_sampling_tolerance=time_sampling_tolerance,
        time_sampling_max_inserted_rows=time_sampling_max_inserted_rows,
        detection_threshold=detection_threshold,
        current_sign_check=current_sign_check,
        sheet=sheet,
    )
    logger.info("writing converted data input=%s output=%s format=%s", input_path, output_path, format)
    return _write_export(
        df,
        report,
        Path(output_path),
        format=format,
        target=target,
        metadata=metadata,
        report_path=report_path,
        report_formats=report_formats,
        write_sidecars=write_sidecars,
        json_sidecar=write_sidecars or None,
    )


def write_export(
    data: pl.DataFrame,
    report: ConversionReport,
    output_path: str | Path,
    format: str = "parquet",
    target: str = "bds",
    metadata: dict[str, Any] | str | Path | None = None,
) -> ConversionReport:
    """Write data returned by ``read_with_report`` and its conversion report beside it.

    The report, ``<output>.conversion-report.json``, records the SHA-256 of the written file. When
    ``read_with_report`` reads that file again it takes the current sign convention from the report, so the
    evidence the first read established is not lost.
    """
    return _write_export(
        data, report, Path(output_path), format=format, target=target, metadata=metadata, json_sidecar=True
    )


def _write_export(
    df: pl.DataFrame,
    report: ConversionReport,
    output_path: Path,
    *,
    format: str,
    target: str,
    metadata: dict[str, Any] | str | Path | None,
    report_path: str | Path | None = None,
    report_formats: tuple[str, ...] | list[str] | str | None = None,
    write_sidecars: bool = False,
    json_sidecar: bool | None = None,
) -> ConversionReport:
    """Write an export; ``json_sidecar`` None writes the JSON report only when the source gave evidence."""
    export_df = to_export_frame(df, target=target)
    try:
        write_dataframe(export_df, output_path, fmt=format)
        with output_path.open("rb") as written:
            report.metadata["output_sha256"] = file_digest(written, "sha256").hexdigest()
    except BatteryDataStewardError:
        raise
    except OSError as exc:
        raise FileIOError(f"Could not write {output_path}: {exc}") from exc

    _apply_conversion_user_metadata(report, _load_metadata(metadata))
    _set_export_report_metadata(report, df, export_df, target=target)
    report.output_path = str(output_path)
    report.columns = list(export_df.columns)

    try:
        if report_path is not None:
            _write_conversion_report_outputs(
                report,
                output_path,
                report_path,
                report_formats=report_formats,
            )
        elif json_sidecar or (json_sidecar is None and _has_source_evidence(report)):
            _write_json_conversion_sidecar(report, output_path)

        if write_sidecars and report.metadata:
            write_json(output_path.with_suffix(output_path.suffix + ".metadata.json"), report.metadata)
    except OSError as exc:
        raise FileIOError(f"Could not write conversion sidecar for {output_path}: {exc}") from exc
    return report


def convert_neware_groups(
    paths: list[str | Path],
    output_dir: str | Path,
    *,
    format: str = "csv",
    profile: str | Path | dict[str, Any] | None = None,
    metadata: dict[str, Any] | str | Path | None = None,
    strict: bool = True,
    keep_raw: bool = False,
    current_sign: str | None = None,
    repair_policy: str = "warn",
    time_sampling_policy: str = "warn",
    time_sampling_interval_s: float | None = None,
    time_sampling_interpolation: str = "linear",
    time_sampling_tolerance: float = 0.1,
    time_sampling_max_inserted_rows: int = 100_000,
    current_sign_check: str = "none",
    write_sidecars: bool = True,
    target: str = "bds",
) -> list[ConversionReport]:
    """Convert content-grouped NEWARE record exports into one output per test."""
    if current_sign is None:
        current_sign = (
            "discharge-positive" if normalize_export_target(target) == "pybamm" else "charge-positive"
        )
    groups = group_neware_record_files(paths)
    profile_data = load_profile(profile)
    user_metadata = _load_metadata(metadata)
    output_root = Path(output_dir)
    reports: list[ConversionReport] = []
    used_outputs: set[Path] = set()

    for index, group in enumerate(groups, start=1):
        primary = Path(str(group["primary_path"]))
        output_stem = _unique_output_stem(str(group.get("output_stem") or primary.stem), index, used_outputs)
        output_path = output_root / f"{output_stem}.{output_suffix_for_target(target)}.{format}"
        used_outputs.add(output_path)

        adapter = get_adapter("neware", primary)
        detection = detect_adapter(primary)
        result = adapter.process(
            primary,
            profile=profile_data,
            strict=strict,
            keep_raw=keep_raw,
            current_sign=current_sign,
            repair_policy=repair_policy,
            options={"neware_record_paths": list(group.get("record_paths", []))},
        )
        sampling = apply_time_sampling_policy(
            result.data,
            policy=time_sampling_policy,
            expected_interval_s=time_sampling_interval_s,
            interpolation_method=time_sampling_interpolation,
            tolerance=time_sampling_tolerance,
            max_inserted_rows=time_sampling_max_inserted_rows,
        )
        result.data = sampling.data
        result.warnings.extend(sampling.warnings)
        if sampling.repair_operations:
            repair_operations = list(result.metadata.get("repair_operations", []))
            repair_operations.extend(sampling.repair_operations)
            result.metadata["repair_operations"] = repair_operations
        result.metadata["time_sampling"] = sampling.metadata
        result.metadata["output_rows"] = result.data.height
        checks = quality_checks(
            result.data,
            provenance=result.provenance,
            current_sign=current_sign,
            current_sign_check=current_sign_check,
        )
        result.metadata["current_sign_confidence"] = checks.get("current_sign_confidence")
        result.metadata["current_sign_sanity"] = checks.get("current_sign_sanity")
        result.metadata["semantic_sources"] = checks.get("semantic_sources")
        result.metadata["step_cycle_semantics"] = checks.get("step_cycle_semantics")
        result.metadata["temperature_semantics_confidence"] = checks.get("temperature_semantics_confidence")
        result.metadata["temperature_semantics"] = checks.get("temperature_semantics")
        result.metadata["clock_divergence"] = checks.get("clock_divergence")
        result.metadata["temperature_excursions"] = checks.get("temperature_excursions")
        _extend_quality_warnings(result.warnings, checks)
        validation = validate(result.data, strict=strict)
        validation.issues.extend(_reading_issues(result.metadata))
        validation.issues.extend(sampling.validation_issues)
        validation.issues.extend(_screen_validation_issues(checks))
        if strict and not validation.valid:
            raise ValidationFailed(validation)

        export_df = to_export_frame(result.data, target=target)
        report = ConversionReport(
            input_path=str(primary),
            output_path=str(output_path),
            cycler=adapter.id,
            schema_version=BDS_SCHEMA_VERSION,
            rows=result.data.height,
            columns=list(export_df.columns),
            validation=validation,
            warnings=result.warnings,
            provenance=result.provenance,
            metadata=dict(result.metadata),
            current_sign=current_sign,
            adapter_version=result.metadata.get("adapter_version"),
            support_tier=result.metadata.get("support_tier", "best_effort"),
            evidence_tier=result.metadata.get("evidence_tier", "best-effort"),
            detection_confidence=_candidate_confidence(detection, adapter.id),
            encoding=result.metadata.get("encoding"),
            delimiter=result.metadata.get("delimiter"),
            header_row=result.metadata.get("header_row"),
            sheet_name=result.metadata.get("sheet_name"),
            raw_rows=result.metadata.get("raw_rows"),
            repair_operations=list(result.metadata.get("repair_operations", [])),
            unmapped_columns=list(result.metadata.get("unmapped_columns", [])),
        )
        _apply_conversion_user_metadata(report, user_metadata)
        report.metadata["neware_file_group"] = group
        _set_export_report_metadata(report, result.data, export_df, target=target)
        write_dataframe(export_df, output_path, fmt=format)
        if write_sidecars or _has_source_evidence(report):
            _write_json_conversion_sidecar(report, output_path)
        if write_sidecars:
            write_json(output_path.with_suffix(output_path.suffix + ".metadata.json"), report.metadata)
        reports.append(report)

    manifest_path = output_root / "neware-group-manifest.json"
    write_json(manifest_path, {"groups": groups, "outputs": [report.to_dict() for report in reports]})
    return reports


def batch_convert(
    input_dir: str | Path,
    output_dir: str | Path,
    *,
    recursive: bool = False,
    manifest_path: str | Path | None = None,
    fail_fast: bool = False,
    format: str = "csv",
    cycler: str | None = "auto",
    profile: str | Path | dict[str, Any] | None = None,
    metadata: dict[str, Any] | str | Path | None = None,
    strict: bool = True,
    keep_raw: bool = False,
    current_sign: str | None = None,
    repair_policy: str = "warn",
    time_sampling_policy: str = "warn",
    time_sampling_interval_s: float | None = None,
    time_sampling_interpolation: str = "linear",
    time_sampling_tolerance: float = 0.1,
    time_sampling_max_inserted_rows: int = 100_000,
    detection_threshold: float = 0.1,
    current_sign_check: str = "none",
    write_sidecars: bool = False,
    sheet: str | int | None = None,
    excel_sheets: str = "auto",
    target: str = "bds",
) -> list[dict[str, Any]]:
    """Convert a directory or archive of raw exports and optionally write a JSONL manifest."""
    if current_sign is None:
        current_sign = (
            "discharge-positive" if normalize_export_target(target) == "pybamm" else "charge-positive"
        )

    input_root = Path(input_dir)
    if not input_root.exists():
        raise FileIOError(f"Input path does not exist: {input_root}")
    if not input_root.is_dir() and not input_root.is_file():
        raise FileIOError(f"Input path is not a file or directory: {input_root}")
    output_root = Path(output_dir)
    if output_root.exists() and not output_root.is_dir():
        raise FileIOError(f"Output path is not a directory: {output_root}")
    if excel_sheets == "name" and sheet is None:
        raise ConversionError("batch excel_sheets='name' requires sheet=<sheet name> or CLI --sheet.")

    records: list[dict[str, Any]] = []
    written: dict[str, list[Path]] = {}
    with batch_sources(input_root, recursive=recursive, supported_suffixes=_BATCH_INPUT_SUFFIXES) as sources:
        for source in sources:
            path = source.path
            relative = source.relative_path
            try:
                records.extend(
                    _batch_convert_one(
                        path,
                        output_root,
                        relative,
                        format=format,
                        cycler=cycler,
                        profile=profile,
                        metadata=metadata,
                        strict=strict,
                        keep_raw=keep_raw,
                        current_sign=current_sign,
                        repair_policy=repair_policy,
                        time_sampling_policy=time_sampling_policy,
                        time_sampling_interval_s=time_sampling_interval_s,
                        time_sampling_interpolation=time_sampling_interpolation,
                        time_sampling_tolerance=time_sampling_tolerance,
                        time_sampling_max_inserted_rows=time_sampling_max_inserted_rows,
                        detection_threshold=detection_threshold,
                        current_sign_check=current_sign_check,
                        write_sidecars=write_sidecars,
                        sheet=sheet,
                        excel_sheets=excel_sheets,
                        target=target,
                        archive_path=source.archive_path,
                        archive_member=source.archive_member,
                        written=written,
                        fail_fast=fail_fast,
                    )
                )
            except Exception as exc:
                record = {
                    "status": "error",
                    "record_type": "error",
                    "input_path": str(path),
                    "output_path": None,
                    "archive_path": str(source.archive_path) if source.archive_path else None,
                    "archive_member": source.archive_member,
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                }
                records.append(record)
                if fail_fast:
                    _write_manifest(manifest_path, records)
                    raise

    _write_manifest(manifest_path, records)
    return records


def validate_file(
    path: str | Path,
    *,
    schema_version: str = BDS_SCHEMA_VERSION,
    strict: bool = True,
) -> ValidationReport:
    """Validate an existing normalized CSV, Excel, or Parquet file."""
    input_path = Path(path)
    _ensure_input_file(input_path)
    try:
        df = read_bds_like(input_path)
        if looks_like_bdf_export_frame(df):
            df = from_bdf_export_frame(df)
        report = validate(df, schema_version=schema_version, strict=strict)
        if report.valid or not looks_like_export_frame(df):
            return report
        return validate_export_frame(df, strict=strict)
    except OSError as exc:
        raise FileIOError(f"Could not read {input_path}: {exc}") from exc


_BATCH_INPUT_SUFFIXES = {
    ".csv",
    ".txt",
    ".tsv",
    ".xlsx",
    ".xls",
    ".mpt",
    ".mpr",
    ".dta",
    ".ism",
    ".mf4",
    ".mat",
    ".parquet",
    ".zip",
    ".tar",
    ".tgz",
}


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
    """Convert an EIS file to an eisfit-compatible standardized table.

    Declared units are as in :func:`read_eis`. The report records how the table was read
    (``eis-source``) and any lookup file it depends on (``eis-frequency-lookup``) as
    ``info`` issues with structured ``details``.
    """
    input_path = Path(input_path)
    _ensure_input_file(input_path)
    try:
        return _convert_eis(
            input_path,
            output_path,
            format=format,
            sheet=sheet,
            phase_unit=phase_unit,
            frequency_unit=frequency_unit,
            impedance_unit=impedance_unit,
            electrode_area_cm2=electrode_area_cm2,
        )
    except BatteryDataStewardError:
        raise
    except OSError as exc:
        raise FileIOError(f"Could not convert EIS file {input_path}: {exc}") from exc


def _set_export_report_metadata(
    report: ConversionReport,
    internal_df: pl.DataFrame,
    export_df: pl.DataFrame,
    *,
    target: str,
) -> None:
    report.metadata["export_format"] = EXPORT_FORMAT_VERSION
    report.metadata["export_target"] = normalize_export_target(target)
    report.metadata["internal_columns"] = list(internal_df.columns)
    report.metadata["export_columns"] = list(export_df.columns)
    _, rewritten = iso_date_time_from_unix(internal_df)
    if rewritten:
        report.metadata["export_date_time"] = {"rule": DATE_TIME_EXPORT_RULE, "values_rewritten": rewritten}


def _screen_validation_issues(checks: dict[str, Any]) -> list[ValidationIssue]:
    """Warning-level issues for clock-divergence and temperature-excursion events (never errors)."""
    return [
        ValidationIssue(level, code, message, column)
        for level, code, message, column in screen_issues(checks)
    ]


def _extend_quality_warnings(warnings: list[str], checks: dict[str, Any]) -> None:
    temperature = checks.get("temperature_semantics")
    if isinstance(temperature, dict) and temperature.get("confidence") == "low":
        warning = str(
            temperature.get("warning")
            or "Temperature was mapped as ambient/chamber but may represent a surface sensor."
        )
        if warning not in warnings:
            warnings.append(warning)


# report fields that carry evidence read from the source; user metadata cannot replace them, and a report
# that has any of them is written as JSON beside the export
_SOURCE_EVIDENCE_KEYS = (
    "source_columns",
    "derived_clock_columns",
    "step_capacity_check",
    "neware_timestamp_ties",
    "source_context",
    "header_less_rows",
    "neware_record_timing",
)


def _has_source_evidence(report: ConversionReport) -> bool:
    return any(key in report.metadata for key in _SOURCE_EVIDENCE_KEYS) or any(
        issue.code in {"source-time-ties", "backward-test-time", "current-sign-unverified"}
        for issue in report.validation.issues
    )


def _apply_conversion_user_metadata(report: ConversionReport, user_metadata: dict[str, Any]) -> None:
    protected_keys = (*_SOURCE_EVIDENCE_KEYS, "current_sign_normalization", "output_sha256")
    user_metadata = {key: value for key, value in user_metadata.items() if key not in protected_keys}
    report.metadata.update(user_metadata)


def _json_conversion_sidecar(output_path: Path) -> Path:
    return output_path.with_suffix(output_path.suffix + ".conversion-report.json")


def _with_export_current_sign(path: Path, profile: dict[str, Any]) -> dict[str, Any]:
    """The profile, with the current sign of a BDS export taken from the conversion report written beside it.

    An export holds no evidence of its sign convention. Its report does, and is trusted only while the SHA-256 it
    records is that of the file being read; a sign the profile declares takes precedence.
    """
    sidecar = _json_conversion_sidecar(path)
    if profile.get("raw_current_sign") or not sidecar.is_file():
        return profile
    try:
        recorded = json.loads(sidecar.read_text(encoding="utf-8")).get("metadata") or {}
        with path.open("rb") as handle:
            matches = recorded.get("output_sha256") == file_digest(handle, "sha256").hexdigest()
    except (OSError, ValueError, AttributeError):
        return profile
    sign = (recorded.get("current_sign_normalization") or {}).get("effective_sign")
    if not matches or sign not in {"charge-positive", "discharge-positive"}:
        return profile
    evidence = recorded["current_sign_normalization"].get("evidence") or "not recorded"
    basis = f"BDS conversion report {sidecar.name} (SHA-256 of this file verified); first read: {evidence}"
    return {**profile, "raw_current_sign": sign, "current_sign_basis": basis}


def _write_json_conversion_sidecar(report: ConversionReport, output_path: Path) -> None:
    path = _json_conversion_sidecar(output_path)
    report.metadata["report_outputs"] = {"json": str(path)}
    write_json(path, report.to_dict())


def _write_conversion_report_outputs(
    report: ConversionReport,
    output_path: Path,
    report_path: str | Path,
    *,
    report_formats: tuple[str, ...] | list[str] | str | None,
) -> None:
    from .reporting import REPORT_FORMATS, write_conversion_report

    paths = _conversion_report_paths(
        output_path,
        report_path,
        report_formats=_normalize_report_formats(report_formats),
        supported_formats=REPORT_FORMATS,
    )
    if _has_source_evidence(report):
        paths.setdefault("json", _json_conversion_sidecar(output_path))
    report.metadata["report_outputs"] = {fmt: str(path) for fmt, path in paths.items()}
    for path in paths.values():
        write_conversion_report(report, path)


def _conversion_report_paths(
    output_path: Path,
    report_path: str | Path,
    *,
    report_formats: tuple[str, ...] | None,
    supported_formats: tuple[str, ...],
) -> dict[str, Path]:
    default_formats = _default_report_formats(report_formats)
    if str(report_path).strip().lower() == "auto":
        return {fmt: output_path.parent / f"{output_path.stem}.report.{fmt}" for fmt in default_formats}

    path = Path(report_path)
    suffix = path.suffix.lower().lstrip(".")
    if report_formats is None and suffix in supported_formats:
        return {suffix: path}
    if report_formats is not None and suffix in supported_formats:
        return {fmt: path.with_suffix(f".{fmt}") for fmt in report_formats}
    if suffix and suffix not in supported_formats and report_formats is None:
        raise UnsupportedFormatError(
            f"Unsupported conversion report format '{suffix}'. Supported formats: {', '.join(supported_formats)}."
        )
    output_dir = path
    return {fmt: output_dir / f"{output_path.stem}.report.{fmt}" for fmt in default_formats}


def _default_report_formats(report_formats: tuple[str, ...] | None) -> tuple[str, ...]:
    formats = ["json", "pdf"]
    for fmt in report_formats or ():
        if fmt not in formats:
            formats.append(fmt)
    return tuple(formats)


def _normalize_report_formats(
    formats: tuple[str, ...] | list[str] | str | None,
) -> tuple[str, ...] | None:
    if formats is None:
        return None
    if isinstance(formats, str):
        values = [item.strip() for item in formats.split(",")]
    else:
        values = [str(item).strip() for item in formats]
    normalized = tuple(item.lower().lstrip(".") for item in values if item)
    from .reporting import REPORT_FORMATS

    unsupported = [item for item in normalized if item not in REPORT_FORMATS]
    if unsupported:
        raise UnsupportedFormatError(
            f"Unsupported conversion report format(s): {unsupported}. "
            f"Supported formats: {', '.join(REPORT_FORMATS)}."
        )
    return normalized or None


def _load_metadata(metadata: dict[str, Any] | str | Path | None) -> dict[str, Any]:
    if metadata is None:
        return {}
    if isinstance(metadata, dict):
        return metadata
    path = Path(metadata)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise FileIOError(f"Could not read metadata file {path}: {exc}") from exc
    except JSONDecodeError as exc:
        raise ConversionError(f"Metadata file {path} is not valid JSON: {exc}") from exc


def _ensure_input_file(path: Path) -> None:
    if not path.exists():
        raise FileIOError(f"Input file does not exist: {path}")
    if not path.is_file():
        raise FileIOError(f"Input path is not a file: {path}")


def _write_manifest(path: str | Path | None, records: list[dict[str, Any]]) -> None:
    if path is None:
        return
    write_jsonl(path, records)


def _unique_output_stem(stem: str, index: int, used_outputs: set[Path]) -> str:
    safe = "".join(char if char.isalnum() or char in {"-", "_", "."} else "_" for char in stem).strip("._")
    safe = safe or f"neware-test-{index:03d}"
    candidate = safe
    counter = 2
    while any(path.stem.startswith(candidate) for path in used_outputs):
        candidate = f"{safe}-{counter}"
        counter += 1
    return candidate


def _auto_process_timeseries(
    input_path: Path,
    *,
    detection: DetectionResult,
    profile: dict[str, Any],
    strict: bool,
    keep_raw: bool,
    current_sign: str,
    repair_policy: str,
    detection_threshold: float,
    options: dict[str, Any],
) -> tuple[Adapter, AdapterResult]:
    adapter_by_id = {adapter.id: adapter for adapter in all_adapters()}
    candidates = [
        candidate
        for candidate in detection.candidates
        if float(candidate.get("confidence") or 0.0) >= detection_threshold
        and candidate.get("cycler") in adapter_by_id
    ]
    if not candidates and detection.cycler in adapter_by_id:
        candidates = [{"cycler": detection.cycler, "confidence": detection.confidence}]
    if not any(candidate.get("cycler") == "generic" for candidate in candidates):
        candidates.append({"cycler": "generic", "confidence": 0.0})

    failures: list[str] = []
    fallback: tuple[Adapter, AdapterResult] | None = None
    for candidate in candidates:
        adapter = adapter_by_id[str(candidate["cycler"])]
        try:
            result = adapter.process(
                input_path,
                profile=profile,
                strict=False,
                keep_raw=keep_raw,
                current_sign=current_sign,
                repair_policy=repair_policy,
                options=options,
            )
            report = validate(result.data, strict=True)
            if report.valid:
                return adapter, result
            fallback = fallback or (adapter, result)
            failures.append(f"{adapter.id}: " + "; ".join(issue.message for issue in report.issues))
        except InconsistentSourceError:
            raise
        except BatteryDataStewardError as exc:
            failures.append(f"{adapter.id}: {exc}")

    if fallback is not None and not strict:
        return fallback
    raise ConversionError(
        "Auto detection could not produce a valid time-series table. " + " | ".join(failures)
    )


def _batch_output_path(folder: Path, source: Path, ending: str, written: dict[str, list[Path]]) -> Path:
    """Return the output path of `source`: its stem, and its extension too where this batch has used the stem.

    A number follows only if that name is used as well, such as for the same file in a folder and in an archive.
    `written` holds the output files of this batch by case-folded path.
    """

    def is_written(path: Path) -> bool:
        # `Cell1` and `cell1` name the same file where the file system ignores case.
        similar = written.get(str(path).casefold(), [])
        return path in similar or (path.exists() and any(path.samefile(other) for other in similar))

    names = chain([source.stem, source.name], (f"{source.name}-{number}" for number in count(2)))
    return next(path for name in names if not is_written(path := folder / f"{name}{ending}"))


def _batch_convert_one(
    path: Path,
    output_root: Path,
    relative: Path,
    *,
    format: str,
    cycler: str | None,
    profile: str | Path | dict[str, Any] | None,
    metadata: dict[str, Any] | str | Path | None,
    strict: bool,
    keep_raw: bool,
    current_sign: str,
    repair_policy: str,
    time_sampling_policy: str,
    time_sampling_interval_s: float | None,
    time_sampling_interpolation: str,
    time_sampling_tolerance: float,
    time_sampling_max_inserted_rows: int,
    detection_threshold: float,
    current_sign_check: str,
    write_sidecars: bool,
    sheet: str | int | None,
    excel_sheets: str,
    target: str,
    archive_path: Path | None,
    archive_member: str | None,
    written: dict[str, list[Path]],
    fail_fast: bool = False,
) -> list[dict[str, Any]]:
    sheet_values: list[str | int | None] = [sheet]
    if path.suffix.lower() in {".xlsx", ".xls"} and excel_sheets in {"all", "first"} and sheet is None:
        import pandas as pd

        sheet_names = list(pd.ExcelFile(path).sheet_names)
        sheet_values = sheet_names if excel_sheets == "all" else sheet_names[:1]

    records: list[dict[str, Any]] = []
    output_folder = output_root / relative.parent
    for sheet_value in sheet_values:
        try:
            kind = detect_kind(path, sheet=sheet_value)
            if (
                kind.kind == "unsupported"
                and profile_column_map(load_profile(profile))
                and path.suffix.lower() in {".csv", ".txt", ".tsv"}
            ):
                kind = DataKindResult("timeseries", 1.0, "Explicit time-series mapping profile", str(path))
            output_suffix = "eis" if kind.kind == "eis" else output_suffix_for_target(target)
            sheet_ending = f"_{sheet_value}" if sheet_value is not None else ""
            ending = f"{sheet_ending}.{output_suffix}.{format}"
            output_path = _batch_output_path(output_folder, relative, ending, written)
            base_record = {
                "input_path": str(path),
                "archive_path": str(archive_path) if archive_path else None,
                "archive_member": archive_member,
                "sheet_name": sheet_value,
                "data_kind": kind.kind,
                "kind_confidence": kind.confidence,
                "kind_reason": kind.reason,
            }
            if path.suffix.lower() == ".ism" and (twin := list_of_same_spectrum(path)):
                records.append(
                    {
                        "status": "skipped",
                        "record_type": "skipped",
                        "output_path": None,
                        "skip_reason": f"the same spectrum is read from {twin.name}",
                        **base_record,
                    }
                )
                continue
            if kind.kind == "unsupported":
                records.append(
                    {
                        "status": "unsupported",
                        "record_type": "skipped",
                        "output_path": None,
                        "skip_reason": kind.reason,
                        **base_record,
                    }
                )
                continue
            if kind.kind == "procedure":
                procedure = read_procedure(path)
                procedure_path = _batch_output_path(output_folder, relative, ".procedure.json", written)
                procedure_path.parent.mkdir(parents=True, exist_ok=True)
                procedure_path.write_text(json.dumps(procedure.to_dict(), indent=2), encoding="utf-8")
                records.append(
                    {
                        "status": "ok",
                        "record_type": "procedure",
                        "output_path": str(procedure_path),
                        "procedure": procedure.summary(),
                        **base_record,
                    }
                )
                continue
            if kind.kind == "eis":
                report = convert_eis(path, output_path, format=format, sheet=sheet_value)
                records.append(
                    {
                        "status": "ok",
                        "record_type": "converted",
                        "output_path": str(output_path),
                        "validation": report.to_dict(),
                        "rows": report.rows,
                        "columns": report.columns,
                        **base_record,
                    }
                )
                continue

            report = convert(
                path,
                output_path,
                format=format,
                cycler=cycler,
                profile=profile,
                metadata=metadata,
                strict=strict,
                keep_raw=keep_raw,
                current_sign=current_sign,
                repair_policy=repair_policy,
                time_sampling_policy=time_sampling_policy,
                time_sampling_interval_s=time_sampling_interval_s,
                time_sampling_interpolation=time_sampling_interpolation,
                time_sampling_tolerance=time_sampling_tolerance,
                time_sampling_max_inserted_rows=time_sampling_max_inserted_rows,
                detection_threshold=detection_threshold,
                current_sign_check=current_sign_check,
                write_sidecars=write_sidecars,
                sheet=sheet_value,
                target=target,
            )
            records.append(
                {
                    "status": "ok",
                    "record_type": "converted",
                    **base_record,
                    **report.to_dict(),
                    "data_kind": "timeseries",
                }
            )
        except Exception as exc:
            if fail_fast:
                raise
            records.append(
                {
                    "status": "error",
                    "record_type": "error",
                    "input_path": str(path),
                    "output_path": None,
                    "sheet_name": sheet_value,
                    "archive_path": str(archive_path) if archive_path else None,
                    "archive_member": archive_member,
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                }
            )
    for record in records:
        if output := record["output_path"]:
            written.setdefault(output.casefold(), []).append(Path(output))
    return records


def _candidate_confidence(detection: DetectionResult, cycler: str) -> float | None:
    if detection.cycler == cycler:
        return detection.confidence
    for candidate in detection.candidates:
        if candidate.get("cycler") == cycler:
            value = candidate.get("confidence")
            return float(value) if value is not None else None
    return None
