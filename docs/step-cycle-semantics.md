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
Duplicate times are admissible only at an independently identified step
boundary. The reader compares the clocks' intervals at their encoded precision
and reports its choice. If the whole-test clocks agree at the elapsed clock's
coarse precision, the reader can retain finer wall-clock intervals corroborated
by time in step. This preserves the observed wall-clock gaps between steps.
A complete step summary can supply active duration across successive steps
when a global clock corroborates the intervals between them. An unresolved
clock conflict stops the read.

For a verified simultaneous boundary pair, the exported samples are separated
by up to one microsecond to retain strict ordering. The charge check uses the
original physical timestamps. Read `neware_clock_checks`, `test_time_source`
and `test_time_duplicate_timestamps_adjusted` in the conversion report.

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
comparison. Each comparison reports integrated and instrument Ah and its
tolerance. A discrepancy beyond this tolerance stops the read. Missing
counters, mixed current signs, insufficient coverage or an unverified step
assignment are reported as partial or unassessable where applicable.

A native clock or capacity contradiction also stops automatic format detection,
including reads with `strict=False`. Retrying a different cycler parser would
discard the evidence that identified the inconsistency.
