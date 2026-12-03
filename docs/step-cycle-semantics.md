# Step and Cycle Semantics

Step and cycle fields are more than column names. Different cycler exports may
use the same words for different concepts, or reuse step numbers inside each
cycle.

## BDS Fields

| Canonical field | Export label | Meaning |
| --- | --- | --- |
| `cycle_index` | `Cycle Count` | Source cycle identifier or count when available. |
| `step_index` | `Step Index` | Source step identifier/count from the procedure when available. |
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
ties at step boundaries. The standard export also preserves the available raw
elapsed, wall and step clock columns for those workbooks. No offset or inferred
timestamp is added. Read `neware_clock_checks`, `neware_timestamp_ties` and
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

A capacity difference beyond tolerance flags the affected step as `mismatch`
in both modes. All records remain available. Unresolved clock contradictions
still stop both modes, including when the input format is detected automatically.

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

A NEWARE test exported to Excel is a main workbook holding every sheet (`unit`,
`test`, `cycle`, `step`, `record`, `log`, `idle`, ...) and, when the records do not
fit, continuation workbooks (`<name>_1.xlsx`, ...) holding only `record` sheets.
The table is built from the record sheets of all of them. Everything else the
workbooks say is kept, as written, in `metadata.source_context`
(`version: bds-source-context/0.1`), and so in the JSON report:

- `files`: each workbook of the test, with its path, SHA-256, role (`main` or
  `continuation`) and sheet names.
- `information`: the key/value cells of the information sheets (`unit`, `test`),
  each with `at` = file, sheet and row. A one-row table is kept as entries with a
  `group` (the `unit` sheet's channel units, `group: "List of unit plans"`).
  Values are not interpreted: a nominal capacity written `-` stays `-`.
- `tables`: each table, with `role`, file, sheet, title, header row, `columns`,
  `row_count` and `rows` (`{row, values}`, values in column order). Roles:
  `programme` (the step plan in `test`), `instrument_steps` (`step`),
  `instrument_cycles` (`cycle`), `events` (`log`), `idle`, `other`. At most
  100,000 rows are kept per table; `truncated` says when more exist.
- `notes`: single-cell rows (sheet titles, the exported file name).
- `clock_offsets`: the start of the test by the first record's `Date` against the
  `unit` and `test` start times, the first step onset and the first logged event,
  and the last record's `Date` against the `unit` end time, in seconds (other
  minus record). An offset of a minute or more is also a read warning. No time is
  changed: which clock is local time is for the user to establish.

Information repeated in a continuation workbook is kept once, with `also_in`
naming the other copy. A value that differs between workbooks is kept from each,
and the read warns. The older Detail/Statis layout does not yet have a
`source_context`.
