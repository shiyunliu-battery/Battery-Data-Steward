# Step and Cycle Semantics

Step and cycle fields are more than column names. Different cycler exports may
use the same words for different concepts, or reuse step numbers inside each
cycle.

## BDS Fields

| Canonical field | Export label | Meaning |
| --- | --- | --- |
| `cycle_index` | `Cycle Count` | Source cycle identifier or count when available. |
| `step_index` | `Step Index` | Source step identifier/count from the procedure when available. |
| `loop_index` | `loop_index` | The tester's own loop counter. It can restart, so it is not a cycle count. Chroma only. |
| `step_label` | `step_label` | The step type as the tester names it. Chroma only. |
| `step_end` | `step_end` | Why the step ended, on its last record: `time`, `voltage`, `current`, `capacity`, `function`, `aborted` or `error`. Chroma only. |
| `record_index` | `Record Index` | Source record/data-point index, or generated row order. |
| `step_time_s` | `Step Time (s)` | Elapsed time within the active step. |
| `test_time_s` | `Test Time (s)` | Elapsed time from the start of the full test. |

The legacy `target=bdf` export uses slash-unit column names and maps
`record_index` to `Step Index / 1` for older compatibility. Prefer the default
`bds` target for new public handoff unless an integration explicitly requires
the legacy BDF-style shape.

## Ambiguity

BDS preserves source step and cycle values when they are present. When a source
file does not contain whole-test time, BDS may reconstruct `test_time_s` from
step time under the selected repair policy and reports that operation in
warnings/provenance.

When several columns look like cycle counters, BDS keeps the aliased one and
reports the others. For Maccor exports with both `Cycle C` (cumulative cycle
counter) and `Cycle P` (procedure or loop counter), `Cycle C` is read as
`cycle_index` and `Cycle P` is reported as an alternative; a profile can name
either. A chosen column that holds one value while another counts up gives a
`cycle-column-constant` warning.

Use `bds explain` or conversion reports to check whether step/cycle fields came
from source columns, were joined from context sheets, or were absent. Use
`bds.summarize_steps(df)` and `bds.summarize_cycles(df)` for quick sanity checks
after reading a file.

## Audit Checks

Audit reports flag decreasing or negative cycle/step values. These warnings do
not prove the file is wrong; they point to cases that need procedure-aware
review before downstream aggregation.

## Accumulator Reset Scope

Cycle summaries must distinguish step-reset and cycle-reset capacity/energy.
The default `summarize_cycles(df)` warns and reports Recorded Maximum labels.
Choose `capacity_reset="cycle"` after confirming cycle resets, or
`capacity_reset="step"` to sum maxima for consecutive step segments. These are
not baseline-aware totals for truncated files or test-wide accumulators.
Conversion metadata records `accumulator_reset_scope` from a mapping profile,
otherwise `unknown`; this is a user declaration, not an inferred quality claim.

An undirected source accumulator is preserved separately. Recognizable state
labels determine directional capacity/energy; a BioLogic `Ns changes` flag is
never treated as a cycle identifier. Unknown state labels no longer infer
charge/discharge from the first character.

## NEWARE record workbooks

The reader checks the whole-test elapsed clock, wall clock, and time in step
before assigning elapsed seconds. Each candidate must cover every sample.
The reader compares the clocks' intervals at their encoded precision
and reports its choice. If the whole-test clocks agree at the elapsed clock's
coarse precision, the reader can retain finer wall-clock intervals corroborated
by time in step. This preserves the observed wall-clock gaps between steps.
A complete step summary can supply active duration across successive steps
when a global clock corroborates the intervals between them. An unresolved
clock conflict stops the read.

When the source clocks cannot resolve two consecutive samples, BDS keeps their
record order and equal timestamps. `Source Time Tie` flags the later row, including
ties at step boundaries. The standard export also preserves the workbook's raw
elapsed, wall and step clocks as `Source Elapsed Time`, `Source Wall Time` and
`Source Step Time`. These columns are written for every record workbook, with
`Source Time Tie` false throughout when nothing ties, so workbooks of one layout
always export the same columns; a layout without one of the clocks has no column
for it. No offset or inferred timestamp is added. Read `neware_clock_checks`, `neware_timestamp_ties` and
`test_time_source` in the conversion report.

The step summary's worksheet order defines its sequence. The reader checks
the recorded step types, clock resets and available cycle and step identifiers.
Local wall time can repeat during a clock rollback. An interval-based date
join requires all records, all steps, and unique assignments in sequence.
A refused join leaves the record sheet's original identifiers intact and
reports `step_context_alignment: refused`.

For a verified join, `neware_step_durations` gives the instrument duration in
seconds (`duration_s`) and the inclusive zero-based endpoints (`first_row`,
`last_row`) in instrument record order. The report includes the original
record count and, when available, the source ID column and endpoint IDs.
Recheck these endpoints when working with resampled data.

For each identifiable occurrence, `step_capacity_check` compares the
trapezoidal integral of measured current to the change in the instrument
capacity counter over the same samples. A step-sheet total is compared when
the record covers both endpoints. Units, current direction, endpoint
variation, clock precision and declared numeric rounding enter the
comparison. When a clock tie makes an interval ambiguous, a continuous
direction-compatible record counter with declared units can supply that
interval's charge within the bounds implied by current and clock resolution.
For interior ties, adjacent intervals are included in the ambiguous block to
avoid counting a rounded clock tick twice. Verified step boundaries keep
counter differences within each step.

For a counter-assisted comparison, `integrated_ah` covers timed intervals,
`counter_supplement_ah` covers ambiguous intervals and `combined_ah` gives their
sum. The report lists the supplemented row pairs. The independent check compares
only the timed intervals with the corresponding portion of the instrument counter.
A whole-step summary total cannot independently validate the supplemented intervals.
Missing counters, mixed current signs, inconsistent increments or insufficient
coverage leave the affected intervals unassessable.

Each step and the file have a status:

| Status | Step | File |
|---|---|---|
| `checked` | every compared interval was timed and agrees | every step `checked` |
| `counter_assisted` | timed intervals agree; some intervals used counter increments | every step checked independently, some with counter increments |
| `counter_only` | no interval was timed: the counter increments are reported, nothing was checked independently | no step checked independently, and some are `counter_only` |
| `partial` | some counters could not be compared | some steps checked independently; others `counter_only`, `partial` or `not_assessable` |
| `mismatch` | a timed comparison is outside tolerance | any step `mismatch` |
| `not_assessable` | nothing could be compared | no step could be compared |

The file takes its weakest step: a file with a `counter_only` or unassessable step
is `partial` even when its other steps needed counter increments.

`checked_steps` counts the steps with at least one independently checked
interval and `counter_only_steps` the steps with none.

Some NEWARE record exports provide `Record Time(h:min:s.ms)` within each step
and a separate calendar clock. When these are the two source clocks and the
recorded step boundaries and step clock are usable, BDS prioritizes
`Record Time` for within-step calculations, including the capacity check.
The table keeps `Step Time (s)`, `Date Time`, and both raw clocks as
`Source Step Time` and `Source Wall Time`. `Test Time (s)` accumulates
the observed step-clock intervals within verified steps and the observed
calendar intervals between steps. A step clock that does not advance while
the calendar clock advances beyond the combined resolution is reported as
a wall-clock fallback for that step.

The JSON report's `metadata.neware_record_timing` identifies the source
clock for each purpose. `analysis_interval_sources` gives the interval
sources, and `wall_clock_fallback_steps` identifies the exceptions.
`step_disagreements` lists steps where the span of
the difference between the clocks exceeds their combined resolution.
It reports the records at the extrema and identifiable interval differences,
with the original values of both clocks and their elapsed differences.
`unverified_step_boundaries` lists transitions whose only whole-test clock
is the calendar clock, with the recorded calendar interval and both source
readings. These boundaries have no independently verified interval.
`step_capacity_check.time_column` identifies the clock used for that check.

A capacity difference beyond tolerance flags the affected step as `mismatch`
in both modes. All records remain available. Unresolved clock contradictions
still stop both modes when the reader cannot establish usable times for the
recorded layout, including with automatic format detection.

NEWARE record-workbook conversions write a JSON conversion report alongside
the table by default, for example `output.parquet.conversion-report.json`.
Downstream software can find mismatches in
`metadata.step_capacity_check.steps`. Each step includes the first and last
zero-based source-record positions in acquisition order and, when present,
the endpoint IDs from `record_column`. Each comparison provides the integrated
and instrument values, signed difference (integral minus instrument over
the compared intervals), and tolerance, all in Ah. The actual tied row pairs
are listed in `metadata.neware_timestamp_ties.pairs`, including whether each
pair crosses a step boundary. Use record IDs to link these findings to
exports that have been resampled.

### The other sheets: `source_context`

A NEWARE test can have a main Excel workbook with `record` and information
sheets (`unit`, `test`, `cycle`, `step`, `log`, `idle`, and others). Continuation
workbooks such as `<name>_1.xlsx` typically contain additional `record` sheets.
BDS builds the exported table from the record sheets and writes the information
sheets to `metadata.source_context` in the JSON report. The version is
`bds-source-context/0.1`.

- `files` lists each workbook with its name, SHA-256, role (`main` or
  `continuation`) and sheet names. A workbook is named by its file name, or, when
  two workbooks of the test share a file name, by its path relative to their
  common folder. Every `file` in the section uses that name, never an absolute
  path, so the same workbooks give the same `source_context` on any machine.
- `information` contains the `unit` and `test` key/value cells. `at` identifies
  the workbook name, sheet, row and column. `value_columns` gives the location of
  each value on that row. A channel-unit entry has a `group` and `key_at` for its
  header cell. When a key has surrounding spaces, `source_key` records the exact
  cell text. A nominal capacity written `-` stays `-`.
- `tables` lists programme, instrument step and cycle summaries, events, idle
  records and other tables. `header_row`, `column_numbers` and each row's `row`
  use one-based Excel coordinates. `columns` preserves the header text and uses
  an empty string for an unnamed column with data. `header_row` is `null` for
  tables without an identified header. `row_count` includes every data row, and
  `truncated` indicates when the report carries only the first 100,000 rows.
- `notes` contains single-cell entries such as sheet titles and source file names.
- `clock_offsets` compares a first step onset when the step is matched and the
  record starts at zero step time, or a logged sample event linked by a unique
  record ID. It includes both cell locations and the difference in seconds
  (other timestamp minus record timestamp). Differences of at least 60 seconds
  on these comparisons also produce a warning. Reported timestamps are preserved.
- `clock_landmark_differences` lists differences between workbook start/end times
  and first/last recorded samples. Those can represent different events, such as
  a test beginning before the first sample, and are available for interpretation.
- `unread_sheets`, when present, identifies sheets that could not be read and
  gives the reason.

`also_in` locates duplicate information in continuation workbooks. Distinct
values are retained with their corresponding workbook locations and a warning.
The `source_context` report applies to the NEWARE record-workbook reader.
