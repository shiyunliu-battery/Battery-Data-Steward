"""Battery Data Steward: battery data inspection, QA, and preprocessing."""

from ._version import __version__
from .api import (
    batch_convert,
    convert,
    convert_eis,
    convert_neware_groups,
    detect,
    detect_kind,
    group_biologic_files,
    group_neware_files,
    list_export_targets,
    list_supported_formats,
    read,
    read_biologic_run,
    read_eis,
    read_eis_monitoring,
    read_procedure,
    read_with_report,
    validate_eis,
    validate_file,
    write_export,
)
from .audit import AuditRecord, AuditReport, audit, audit_file
from .cycle_summary import read_cycle_summary
from .diagnostics import ExplainReport, explain
from .doctor import DoctorReport, doctor
from .exceptions import (
    AmbiguousDetectionError,
    BatteryDataStewardError,
    ConversionError,
    DetectionError,
    FileIOError,
    UnsupportedFeatureError,
    UnsupportedFormatError,
    ValidationFailed,
)
from .export import to_export_frame
from .inspection import InspectionReport, inspect
from .procedure import Procedure, ProcedureEnd, ProcedureStep, ProcedureValue, detect_procedure
from .reporting import (
    render_explain_html,
    write_conversion_report,
    write_conversion_reports,
    write_explain_report,
    write_explain_reports,
    write_inspection_report,
    write_inspection_reports,
)
from .reports import ConversionReport, DetectionResult, ValidationReport
from .schema import BDF_SCHEMA_VERSION, BDS_SCHEMA_VERSION
from .summary import summarize_cycles, summarize_steps
from .validation import validate

__all__ = [
    "AmbiguousDetectionError",
    "AuditRecord",
    "AuditReport",
    "BDF_SCHEMA_VERSION",
    "BDS_SCHEMA_VERSION",
    "BatteryDataStewardError",
    "ConversionReport",
    "ConversionError",
    "DetectionResult",
    "DetectionError",
    "DoctorReport",
    "ExplainReport",
    "InspectionReport",
    "FileIOError",
    "UnsupportedFeatureError",
    "UnsupportedFormatError",
    "ValidationFailed",
    "ValidationReport",
    "__version__",
    "batch_convert",
    "audit",
    "audit_file",
    "convert",
    "convert_eis",
    "convert_neware_groups",
    "detect",
    "detect_kind",
    "detect_procedure",
    "doctor",
    "explain",
    "group_biologic_files",
    "group_neware_files",
    "inspect",
    "list_export_targets",
    "list_supported_formats",
    "read",
    "read_biologic_run",
    "read_cycle_summary",
    "read_eis",
    "read_eis_monitoring",
    "read_procedure",
    "Procedure",
    "ProcedureEnd",
    "ProcedureStep",
    "ProcedureValue",
    "read_with_report",
    "write_export",
    "render_explain_html",
    "summarize_cycles",
    "summarize_steps",
    "to_export_frame",
    "validate",
    "validate_file",
    "validate_eis",
    "write_explain_report",
    "write_explain_reports",
    "write_inspection_report",
    "write_inspection_reports",
    "write_conversion_report",
    "write_conversion_reports",
]
