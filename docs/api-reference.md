# Python API Reference

Stable high-level entry points are exported from `battery_data_steward` and from
the short alias package `bds`.

```python
import battery_data_steward as bds

# or
import bds
```

The public API returns Polars dataframes and report objects. Report objects
provide `to_dict()` and `to_json()` methods for serialization.

## Time-Series Conversion

### `read`

```python
read(
    path,
    cycler=None,
    profile=None,
    strict=True,
    keep_raw=False,
    current_sign="charge-positive",
    repair_policy="warn",
    time_sampling_policy="warn",
    time_sampling_interval_s=None,
    time_sampling_interpolation="linear",
    time_sampling_tolerance=0.1,
    detection_threshold=0.1,
    current_sign_check="none",
    sheet=None,
)
```

Reads a supported cycler export into a normalized Polars dataframe.

Use `cycler="auto"` or `cycler=None` for automatic detection. Use an explicit
cycler id such as `neware`, `arbin`, `maccor`, `biologic`, `novonix`,
`basytec`, `landt`, or `generic` when the source system is known.

`read()` returns a lower-level normalized dataframe for package internals and
advanced users. For public BDS handoff, display, or saved files, convert it to
the export template:

```python
from battery_data_steward.export import to_export_frame

export_df = to_export_frame(df)
```

For real experimental datasets, preserve the raw instrument current sign and
repair documented time-axis issues with:

```python
df = bds.read(
    path,
    cycler="auto",
    current_sign="preserve",
    repair_policy="repair",
)
```

`current_sign="preserve"` keeps the source file's current sign convention.
`repair_policy="repair"` applies documented repairs such as shifting elapsed
test time to start at zero.

The default `time_sampling_policy="warn"` reports gaps without insertion.
Explicit `time_sampling_policy="repair"` checks regular `test_time_s` sampling and
inserts missing samples only when a fixed interval is detected or supplied. Use
`time_sampling_policy="warn"` to report missing time points without insertion,
or set `time_sampling_interval_s=1`, `2`, `10`, or another protocol interval.
The default interpolation method is `time_sampling_interpolation="linear"`.

`current_sign_check="adjacent"` runs an optional conservative O(n) sanity check that
compares adjacent voltage changes with the current direction when
`current_sign` is `charge-positive` or `discharge-positive`. Use
`current_sign_check="none"` to skip this check. The default is `none` so large
files and heuristic-free workflows do not pay the extra scan cost unless they
ask for it.

### `read_with_report`

```python
read_with_report(path, ...)
```

Returns `(dataframe, ConversionReport)`. This is the recommended entry point for
automated pipelines that need conversion warnings, provenance, adapter metadata,
and validation details.

### `convert`

```python
convert(
    input_path,
    output_path,
    format="csv",
    cycler=None,
    profile=None,
    metadata=None,
    strict=True,
    keep_raw=False,
    current_sign=None,
    repair_policy="warn",
    time_sampling_policy="warn",
    time_sampling_interval_s=None,
    time_sampling_interpolation="linear",
    time_sampling_tolerance=0.1,
    detection_threshold=0.1,
    current_sign_check="none",
    report_path=None,
    report_formats=None,
    write_sidecars=False,
    sheet=None,
    target="bds",
)
```

Converts a supported time-series export and writes CSV or Parquet output. The
function returns `ConversionReport`.

`format` must be `csv` or `parquet`. Use `report_path="auto"` for the standard
user workflow: the converted data file is written together with JSON and PDF
reports named from the output stem, for example
`normalized.bds.report.json` and `normalized.bds.report.pdf`.

Use `report_formats=("html", "xlsx")` with `report_path="auto"` to add review
formats while keeping the default JSON and PDF reports. Passing a single report
filename writes the format implied by the suffix, such as `report.json`,
`report.html`, `report.xlsx`, or `report.pdf`. If `write_sidecars=True`, report
and metadata sidecars are written next to the output.

NEWARE record-workbook conversions always include a JSON report. When no JSON
report path is requested, BDS writes `<output filename>.conversion-report.json`
next to the table. Capacity mismatches are reported while retaining the data.

`target` selects the output schema preset. The default `bds` target writes the
standard normalized table. Other targets write staging tables for downstream
tools:

| Target | Output shape |
| --- | --- |
| `bds` | Standard BDS export columns such as `Test Time (s)`, `Voltage (V)`, and `Current (A)`. |
| `bdf` | Legacy BDF-style export with slash-unit column names; not a formal conformance certificate. |
| `duckdb` | Same standard table, recommended with Parquet. |
| `polars` | Same standard table, recommended with Parquet. |
| `battery-archive` | Same standard table for archive-style packaging, recommended with Parquet. |
| `cellpy` | cellpy-like lower-case staging columns. |
| `beep` | BEEP-like lower-case staging columns. |
| `pybamm` | Drive-cycle staging table with `time_s` and `current_a`. |
| `pyprobe` | Diagnostic staging table with `time_s`, `voltage_v`, `current_a`, and optional cycle/step fields. |

Available targets are discoverable with:

```python
bds.list_export_targets()
```

### `write_export`

```python
frame, report = bds.read_with_report("cell.csv")
bds.write_export(frame, report, "cell.bds.parquet")
```

Writes data that `read_with_report` returned, in the same formats and targets as `convert`, and always writes the
conversion report beside it as `<output filename>.conversion-report.json`. The report records the SHA-256 of the
written file (`metadata.output_sha256`). When `read_with_report` reads the export again, it takes the current sign
convention from that report while the file still matches the recorded SHA-256, so the sign established on the
first read is not reported as unverified. A sign declared in the profile takes precedence.

## EIS Conversion

### `read_eis`

```python
read_eis(path, sheet=None, phase_unit=None, frequency_unit=None, impedance_unit=None, electrode_area_cm2=None)
```

Reads an EIS file into the standardized EIS table: `Frequency_Hz`, `Zre_exp_Ohm`,
`Zim_exp_Ohm`, `-Zim_exp_Ohm` and `Phase_exp_deg`, followed by every other source
column with its parsed type. A source column named like a generated column is
omitted when its values match and is otherwise kept as `raw:<name>` with a warning.
Rows are sorted by descending frequency with a stable sort.

Headers such as `Frequency`, `Zre` or `Zmod` name no unit; they are read as Hz and
ohm unless a unit is declared. `frequency_unit` is one of `Hz`, `kHz`, `MHz`,
`mHz`. `impedance_unit` is one of `Ohm`, `mOhm`, `kOhm`, or an area-specific unit
(`Ohm*cm2`, `mOhm*cm2`, `kOhm*cm2`; spellings such as `Ohm cm²` are accepted), which
is divided by `electrode_area_cm2` to give ohm. A declaration that contradicts a
labelled header (`Frequency (Hz)`, `Re(Z)/Ohm`, `Phase(rad)`) is refused, and so is a `phase_unit`
that contradicts a phase column labelled in degrees or radians.

### `read_eis_monitoring`

`read_eis_monitoring(path)` returns the original monitoring rows from a native EC-Lab GEIS text export
in source order, with a zero-based `source_row_index` in the parsed table. For this layout, documented
GEIS monitoring records have zero frequency and zero impedance fields alongside time, voltage and
current. `read_eis` reads the positive-frequency spectrum and warns when monitoring records are present.
The monitoring reader returns an empty table when no such records are recognised.

### `convert_eis`

```python
convert_eis(
    input_path,
    output_path,
    format="csv",
    sheet=None,
    phase_unit=None,
    frequency_unit=None,
    impedance_unit=None,
    electrode_area_cm2=None,
)
```

Converts an EIS file and writes standardized CSV or Parquet output. The returned
report records how the file was read as `info` issues whose `details` hold the
structured record:

- `eis-ec-lab-monitoring`: the input SHA-256 and the original parsed row ranges for the spectrum and the
  separate monitoring records, where the EC-Lab GEIS layout supports the distinction.
- `eis-source`: the source columns used, whether the impedance was cartesian or
  magnitude and phase, the sign in which the imaginary part was stored (`Im(Z)` or
  `-Im(Z)`), each unit and where it came from (`header`, `declared` or `assumed`),
  and the factors applied to give Hz and ohm (with the electrode area when used).
  `columns` names the file's own columns. Where BDS made a column from another one
  (a frequency looked up through `FREQUENCY_ID`, the real and imaginary parts of the
  complex values in `IMPEDANCE_VALUE`), `generated` says which column, from which
  source column and how, and a unit comes from the source column's header, a
  declaration or an assumption, never from the name BDS gave its own column.
  `outputs` says, for each of the five columns BDS writes, which columns of the file
  (or of BDS's table) it came from, how, and its kind: `read`, `converted` (a unit
  factor, or a stored `-Im(Z)` negated), `looked_up`, `parsed` (a part of a complex
  value) or `computed` (`-Zim_exp_Ohm`, the phase from real and imaginary parts, or
  the parts from magnitude and phase). A file that gives the impedance both as
  complex values and as real and imaginary columns is read from its own columns when
  the two agree and refused when they do not.
- `eis-frequency-lookup`: a `frequencies.csv` beside a table that gives only
  `FREQUENCY_ID` values: its name, path, size and SHA-256. The spectra depend on that
  file, so a caller that records its inputs should record it too. A lookup that is
  missing, or that has no value for an identifier in the table, is refused.

Issues without details serialize as before, without a `details` key.

### `validate_eis`

```python
validate_eis(dataframe)
```

Validates an in-memory standardized EIS dataframe and returns
`ValidationReport`.

## Batch Conversion

### `batch_convert`

```python
batch_convert(
    input_dir,
    output_dir,
    recursive=False,
    manifest_path=None,
    fail_fast=False,
    format="csv",
    cycler="auto",
    profile=None,
    metadata=None,
    strict=True,
    keep_raw=False,
    current_sign=None,
    repair_policy="warn",
    time_sampling_policy="warn",
    time_sampling_interval_s=None,
    time_sampling_interpolation="linear",
    time_sampling_tolerance=0.1,
    detection_threshold=0.1,
    current_sign_check="none",
    write_sidecars=False,
    sheet=None,
    excel_sheets="auto",
    target="bds",
)
```

Converts a directory, a single file, or a supported archive. The function returns
a list of per-file records. If `manifest_path` is provided, records are also
written as JSONL.

`excel_sheets` controls workbook handling in batch mode:

| Value | Behavior |
| --- | --- |
| `auto` | Let the adapter select the relevant sheet or sheet group. |
| `first` | Process only the first workbook sheet. |
| `all` | Process each workbook sheet independently. |
| `name` | Process the sheet passed with `sheet`; `sheet` is required. |

Archives are expanded into temporary storage. Supported archive suffixes are
`.zip`, `.tar`, `.tar.gz`, and `.tgz`.

Every member is extracted to a file of its own. Where two members lead to the same
path, such as `a:b.csv` and `a?b.csv` (both `a_b.csv`), or `x/c.csv` and the `c.csv`
in `x.zip` beside it, the later one keeps its file name and goes to a numbered folder
(`~2/a_b.csv`). `archive_member` in the record of each input gives the original name.

If an archive holds the same member twice, only the later entry is converted, and it
gives one record. This is what unpacking a tar file does, and it holds for zip files
as well. `c.csv` and `./c.csv` are the same member.

An output is named after the stem of its input: `cell1.mpt` gives `cell1.bds.csv`.
If an earlier input of the same batch has already written a file of that name, the
output keeps the extension of its input as well:

| Input | Output |
| --- | --- |
| `cell1.mpr` | `cell1.bds.csv` |
| `cell1.mpt` | `cell1.mpt.bds.csv` |

A number follows (`cell1.mpt-2.bds.csv`) if that name is used too, for example when a
folder and an archive hold the same file. Files in a folder are converted in name
order, archive members in the order of the archive. An input that is skipped or fails
does not use a name, and an impedance file (`cell1.eis.csv`) does not collide with a
time series. `output_path` in the record of each input names the file that was written.

## Intake Audit

### `inspect`

```python
report = bds.inspect(
    "raw_export.csv",
    cycler="auto",
    target="bdf",
)
```

Returns a unified `InspectionReport` without writing converted data. Inspection
defaults to preserving source current values, applying no repairs, and warning
about time-sampling gaps without inserting rows. It combines detection,
mapping, validation findings, suspicious headers, unmapped columns, and
suggested actions. Target output is explicitly a mapping preview rather than a
conformance result.

The equivalent CLI is:

```bash
bds inspect raw_export.csv
bds inspect raw_export.csv --target bdf --format json
bds inspect raw_export.csv --output inspect.json --output inspect.html
```

Python callers can write multiple formats with:

```python
bds.write_inspection_reports(report, "reports", formats=("json", "html", "xlsx"))
```

Inspection JSON stores aggregate findings and representative sampling-gap
windows, not source data rows.

### `doctor`

```python
report = bds.doctor("raw_export.csv", cycler="auto")
```

Returns `DoctorReport` for one file without writing converted data. The report
focuses on troubleshooting: data kind, adapter candidates, selected adapter,
missing required columns, validation issues, warnings, unmapped columns,
suspicious headers, suggested next steps, and the minimum anonymized fixture
checklist.

The equivalent CLI is:

```bash
bds doctor raw_export.csv
bds doctor raw_export.csv --json
```

### `explain`

```python
report = bds.explain(
    "raw_export.csv",
    cycler="auto",
    current_sign="preserve",
    repair_policy="warn",
)
```

Returns `ExplainReport` for one file without writing converted data. The report
includes data-kind detection, adapter candidates, selected adapter, confidence,
sheet, source columns, canonical/export column mapping, unit transforms,
current-sign evidence, repair policy, validation issues, warnings, unmapped
columns, and a recommended next action.

The equivalent CLI is:

```bash
bds explain raw_export.csv --text
bds explain raw_export.csv --json report.json --html report.html --xlsx report.xlsx
```

Python callers can write the same formatted diagnostic reports:

```python
bds.write_explain_reports(report, "reports", formats=("json", "html", "xlsx"))
```

PDF output is also supported.

### `audit`

```python
from battery_data_steward.audit import audit

report = audit(
    "raw_exports",
    recursive=True,
    json_path="audit.json",
    html_path="audit.html",
)
```

Audits raw files without writing converted data outputs. The report includes
file-level status, data kind, cycler, detection confidence, quality score,
quality grade, missing required columns, unit conversions, repair operations,
current-sign evidence, duplicate timestamps, non-monotonic time, suspicious flat
voltage/current checks, cycle/step anomaly checks, and errors.

Directory audit skips obvious helper files such as README files, manifests,
metadata/report sidecars, labels, summaries, and procedure files. Optional
columns are reported under `completeness`; missing optional columns are not
quality-score penalties.

The equivalent CLI is:

```bash
bds audit raw_exports --recursive --json audit.json --html audit.html
```

### `audit_file`

```python
from battery_data_steward.audit import audit_file

record = audit_file("raw_export.csv")
```

Returns one `AuditRecord` for a single file.

## Detection and Metadata

### `detect`

```python
detect(path)
```

Returns `DetectionResult` with the selected cycler, confidence score, reason,
candidate list, and path.

### `detect_kind`

```python
detect_kind(path, sheet=None)
```

Returns `DataKindResult` for operational routing. Possible kinds include
`timeseries`, `eis`, `procedure`, `unsupported`, and `unknown`. A `procedure` is a
tester's programme file, not measurement data (`evidence["procedure_format"]`); read it
with `read_procedure`.

### `read_procedure`

```python
read_procedure(path)
detect_procedure(path)
```

Reads a tester's procedure file into the steps the instrument was told to run. Maccor
procedure files written as XML (`<MaccorTestProcedure>`, usually `*.000`) are supported;
`detect_procedure` returns `"maccor-procedure-xml"` for them and `None` otherwise.

Returns a `Procedure` (`to_dict()` for JSON) with the file's SHA-256, the Maccor build and
file-format versions, the description, and one `ProcedureStep` per step in file order
(`number` is the step number the instrument's step column uses):

| Field | Meaning |
| --- | --- |
| `type`, `kind` | The step type as written (`Dischrge`, `Do 1`) and BDS's name for it: `rest`, `charge`, `discharge`, `loop_start`, `loop_end`, `advance_cycle`, `end`, `charge_function`, `discharge_function`, `waveform`, or `other`. |
| `mode`, `setpoint` | The control mode (`current`, `voltage`, `power`, `resistance`) and its value. |
| `limits` | Limits set on the step, such as the voltage limit of a constant-current charge. |
| `ends` | Each end condition: quantity, operator, value, the step it goes to, and `safety` for a Maccor channel-safety end. |
| `reports` | How often the instrument records (a time, voltage or current interval). |
| `loop` | The loop label of a Do or Loop step. |

Every value keeps its text (`text`) next to BDS's reading (`value`, `unit`): a number is read
in the unit of the step mode (A, V, W, ohm), a `C` suffix as a C-rate (`unit: "C-rate"`),
`hh:mm:ss` or `d:hh:mm:ss` as seconds, and a loop count as `count`. This reading follows the
files, not the instrument's documentation (`quantity_basis`). Formulas and waveform names
keep their text with no number. `issues` lists what BDS could not name, such as a step type
it does not know or an end condition that goes outside the procedure. Malformed XML and
binary procedure files raise `UnsupportedFormatError`.

`batch_convert` writes each procedure file it meets as `<name>.procedure.json` (record type
`procedure`; for inputs with the same stem see [Batch Conversion](#batch-conversion)), and
`explain` and `doctor` report the status `procedure`.

### `list_supported_formats`

```python
list_supported_formats()
```

Returns adapter metadata including cycler id, display name, support tier,
evidence tier, extensions, unsupported extensions, and adapter version.

### `group_neware_files`

```python
group_neware_files(paths)
```

Groups NEWARE record exports by file content when a single test is split across
multiple files.

### `convert_neware_groups`

```python
convert_neware_groups(paths, output_dir, ...)
```

Converts grouped NEWARE record exports into one output per grouped test.

### BioLogic EC-Lab linked runs

```python
from bds import group_biologic_files, read_biologic_run

groups = group_biologic_files("raw_exports")
table, report = read_biologic_run("raw_exports/experiment_settings.mps")
table.write_parquet("experiment.bds.parquet")
report.write_json("experiment.conversion-report.json")
```

Both functions accept a directory of native exports, an EC-Lab settings file
with neighbouring measurements, or an explicit list of paths. If discovery
finds several runs, pass the selected run's measurement paths and its
`settings_path` when available. Discovery lists the related sources, their
technique numbers, which ones are spectra, and evidence that prevents direct
stitching. A settings file can describe a programme that was reused. The text
file's acquisition timestamp, device, channel and numbered filename identify
the actual run. Binary-only discovery uses the recorded acquisition timestamp,
the numbered native filename and the filename channel within one directory.
It requires the optional `mpr` dependency. With both extensions supplied for the
same stem, discovery selects the `.mpt` and lists the `.mpr` as an alternative.
Without a numbered settings programme, completeness is limited to the supplied
files. Consecutive technique numbers do not establish how the experiment ended.

`read_biologic_run` checks the measured time at every technique boundary.
It preserves elapsed seconds, measured rows and the order inside each source.
It also supports absolute timestamps in the native time column when the file
records the acquisition origin. If clocks overlap, restart, or required
measurement channels are unavailable, read the affected files individually.
Linked loops and mixed EIS/time-series runs are available through discovery with
their technique and loop boundaries. Read spectra through `read_eis`.

Use `source_file`, `source_record_index` and `source_technique_index` to trace
rows. The original local labels are in `source_cycle_index` and
`source_step_index` where present. Standard labels in the combined table are
unique across files. They do not assert that a technique includes a complete
physical cycle. The conversion report records source hashes and row ranges,
the measured time at every boundary, and per-source validation and provenance.

The naming and export options are documented in the
[EC-Lab Software User's Manual](https://mmrc.caltech.edu/BioLogic%20Echem/ECLab%20Manuals/EC-Lab%20software%20user%27s%20manual.pdf)
(sections 2.5.3.1, 2.7, 2.11.1, 2.14.3 and 5.2.2). The linked-run regression
fixtures contain reduced original headers and the first and last two measured
records from [Samsung 26J, EC-Lab 11.36](https://doi.org/10.57745/R9Y6UR)
by Eduardo Redondo-Iglesias, Simone Sottile and Marwan Hassini, and
[A123 4.4 Ah, EC-Lab 10.40](https://doi.org/10.57745/YNYCGN) by Eduardo
Redondo-Iglesias, Clément Dufour and Bei Tian. Both were published in 2023 under
the Etalab Open Licence 2.0.

## Validation

### `validate`

```python
validate(dataframe, schema_version=..., strict=True)
```

Validates an in-memory normalized dataframe and returns `ValidationReport`.

### `validate_file`

```python
from battery_data_steward.api import validate_file

validate_file(path, schema_version=..., strict=True)
```

Validates an existing normalized CSV, Excel, or Parquet file on disk. This helper
is available from `battery_data_steward.api`.

## Reports

### `ConversionReport`

`ConversionReport` includes:

- `input_path` and `output_path`;
- `cycler`, `adapter_version`, `support_tier`, `evidence_tier`, and `detection_confidence`;
- `schema_version`, `rows`, and `columns`;
- `validation`, a `ValidationReport`;
- `warnings`, `provenance`, and `metadata`;
- source details such as `encoding`, `delimiter`, `header_row`, `sheet_name`,
  and `raw_rows`;
- `repair_operations` and `unmapped_columns`;
- `current_sign`.

Time-sampling findings are stored in `metadata["time_sampling"]` when the
time-series path is used. The record includes policy, expected interval,
interval confidence, missing sample count, gap locations, interpolation method,
and inserted row count when repair is applied.

When a status or mode column sets the current sign, `metadata["current_sign_normalization"]["direction_labels"]`
lists each distinct value of that column with the direction BDS read it as (`charge`, `discharge`,
`rest`, or `null` for a value it does not classify), its row count, and how many of its rows carry
a nonzero current. A Maccor `Md` column, for example, gives `C` charge, `D` discharge, `R` rest,
and leaves `O` and `SBr` unclassified on zero-current rows. The `basis` says that this is BDS's
label vocabulary, not the tester's documentation.

Current-sign and step/cycle sanity findings are stored in
`metadata["current_sign_sanity"]`, `metadata["current_sign_confidence"]`,
`metadata["semantic_sources"]`, and `metadata["step_cycle_semantics"]`.
Temperature semantic findings are stored in `metadata["temperature_semantics"]`
and `metadata["temperature_semantics_confidence"]`. These
records are conservative diagnostics; they warn about trust-affecting ambiguity
but do not automatically change scientific semantics.

### `ValidationReport`

`ValidationReport` includes:

- `valid`;
- `schema_version`;
- `rows`;
- `columns`;
- `issues`.

Each issue includes `level`, `code`, `message`, and an optional `column`.
Production pipelines should branch on `valid` and issue `code` values rather
than parsing free-text messages.

### `DetectionResult`

`DetectionResult` includes:

- `cycler`;
- `confidence`;
- `reason`;
- `candidates`;
- `path`.

### `ExplainReport`

`ExplainReport` includes:

- `status`;
- `data_kind`;
- `detection`;
- `selected_adapter` and `confidence`;
- `sheet`;
- `source_columns`, `canonical_columns`, and `export_columns`;
- `column_mapping` and `unit_transforms`;
- `current_sign` and `current_sign_evidence`;
- `repair_policy`;
- `validation`, `warnings`, `unmapped_columns`, and `time_sampling`;
- `recommended_next_action`;
- `error_type` and `error` when diagnostics cannot complete conversion.

## Batch Records

`batch_convert()` and `bds batch` use these record semantics:

| Status | Record type | Meaning |
| --- | --- | --- |
| `ok` | `converted` | A time-series or EIS file was converted. |
| `unsupported` | `skipped` | The file was identified as unsupported or non-raw helper content. |
| `skipped` | `skipped` | A Zahner `.ism` spectrum whose points were converted from the ASCII list beside it. |
| `error` | `error` | Conversion was attempted and failed. |

Common fields include:

| Field | Meaning |
| --- | --- |
| `input_path` | Path used by the converter. For archive members this is the temporary extracted path. |
| `output_path` | Output file written for this input; `null` for skipped and error records. |
| `archive_path` | Source archive path when the record came from an archive. |
| `archive_member` | Original member name inside an archive. |
| `sheet_name` | Workbook sheet used for the record, or `null`. |
| `data_kind` | Detected operational kind. |
| `kind_confidence` | Confidence score from `detect_kind()`. |
| `kind_reason` | Human-readable reason from `detect_kind()`. |
| `record_type` | `converted`, `skipped`, or `error`. |

Converted time-series records include serialized `ConversionReport` fields. EIS records
include validation details, row count, and columns. Skipped records include
`skip_reason`. Error records include `error_type` and `error`.

## Exceptions

Public API callers should catch `BatteryDataStewardError` or one of its
subclasses:

- `DetectionError`
- `AmbiguousDetectionError`
- `UnsupportedFormatError`
- `UnsupportedFeatureError`
- `ConversionError`
- `FileIOError`
- `ValidationFailed`

`ValidationFailed` carries the validation report that caused strict validation to
fail.

EIS input cleanup skips entirely empty rows and exact repeated header rows with
notices, while partly invalid rows and non-positive frequencies still fail.
`phase_unit="deg"` or `"rad"` explicitly sets phase units. Without an override,
explicit column units take precedence; unitless phase headers assume degrees
with a warning. `convert_eis` retains notices in `ValidationReport.issues`.

Time-series mapping profiles accept `date_order` (`dayfirst` or `monthfirst`),
`encoding`, `decimal_separator` (`"."` or `","`), and `accumulator_reset_scope`. Dotted dates default to day-first.
Without a declared `date_order`, slash dates are read in the order the file shows (a field above 12, or agreement
of wall-clock steps with the elapsed time where the date changes) and otherwise month-first with a warning; the
outcome is in `report.metadata["date_order"]` (`order`, `source`: `profile`, `inferred`, `ambiguous` or
`inconsistent`). Headerless wide tables need
explicit column mappings. Unknown status labels preserve recorded current;
source power is preserved with a warning if current values change sign.

`convert` and `batch_convert` use target-aware current signs when `current_sign`
is omitted: discharge-positive for PyBaMM and charge-positive otherwise.

`summarize_cycles(df, capacity_reset="unknown")` reports maxima with an explicit
warning and Recorded Maximum labels. `capacity_reset="cycle"` uses per-cycle
maxima; `"step"` sums consecutive step-segment maxima, including repeated step
identifiers. Both require complete zero-based accumulator coverage. Test-wide
accumulators require a separate baseline-aware calculation.

Batch `excel_sheets="all"` records individual successes and failures and continues
unless fail-fast is requested. Multiple Arbin channel sheets require explicit
selection or per-sheet batch conversion.
