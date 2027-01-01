# Changelog

## 0.7.19 - 2027-01-01

- `batch_convert()` and `bds batch`: **lost results fixed.** Inputs with the same stem in one folder, such as `cell1.mpr`
  and `cell1.mpt` or Maccor `cell1.001` and `cell1.002`, were written to the same output, and only the last one was left.
  The first one converted now keeps the name `cell1.bds.csv`; the output of each later one keeps the extension of its
  input (`cell1.mpt.bds.csv`). This also holds for procedure files, workbook sheets, and a folder beside an archive of its
  name. Other output names are unchanged. Convert folders with such files again: `cell1.bds.csv` held the data of the
  last input and now holds that of the first.
- Batch records: `output_path` is `null` for every input that failed. A workbook that could not be opened, or a run with
  `fail_fast`, named an output that was not written or came from another input.
- A `.tar` file whose last member is an `.xlsx` or `.zip` file was read as that file, and the other members were left
  out without a message. It is now read as a tar file.
- `batch_convert()` and `bds batch`: **wrong data fixed.** Two members of an archive could be extracted to the same
  temporary file, and both were then converted from the data of the second one with the status `ok`. This happened for
  names that differ only in replaced characters (`a:b.csv` and `a?b.csv`), for a nested archive beside a folder of its
  name (`x.zip` and `x/`), and for archives in a folder whose own names differ only in replaced characters. Each member
  now has a file of its own, also where the file system ignores case (`Cell1.csv` and `cell1.csv`). File names are
  unchanged, and the outputs of such members are kept apart as described above.
- An archive that holds the same member twice gives one record, from the later entry, as when a tar file is unpacked.
  It gave two records, both with the data of the later entry.
- A nested archive beside a file of its name without the extension (`x.zip` and `x`, `x.tar.gz` and `x.tar`) no longer
  stops the batch.
- `chroma`: read the Detail report of the 17020 software (first line `Channel:`; bdc_000426). Its current is already
  signed, the time comes from `DWell Time(ms)` and `Step DWell Time(ms)`, and the signed per-step `Capacity(Ah)` is
  split into charge and discharge. The Step report beside it has one row per step: it is detected as `summary`, and
  reading it as a time series is refused.
- `zahner`: read Thales binary spectra (`.ism`; bdc_000412, bdc_000426) and lists saved as `.csv`, with or without
  Excel's `sep=,` line. `batch_convert()` converts the list only when an `.ism` file beside it holds the same points
  and records the `.ism` file as `skipped`.
- `maccor`: the mode letters in a column named `MD` split the shared `Capacity` and `Energy` counters into charge and
  discharge (bdc_000154).
- `basytec`: `Ah[Ah]` is the net charge of the test and no longer read as the charge capacity; it is now
  `source_capacity_ah`. Charge and discharge capacity come from `Ah-Charge` and `Ah-Discharge` or from the signed
  `Ah-Step`, and the energies from `Wh[Wh]` and `Wh-Step` in the same way (bdc_000015, bdc_000398).
- `scienlab`: the charge counters `Qpos[As]` and `Qneg[As]` of a report are read as charge and discharge capacity
  (bdc_000303).
- `autolab`: NOVA text exports with `WE(1).` columns are recognised, also when several measurements were written to one
  file. Their net charge is read as `source_capacity_ah` (bdc_000217).
- `repower`: a table with only common headers such as `Voltage(V)` and `Current(A)` is no longer detected as Repower
  (bdc_000146, bdc_000194, bdc_000426). Its values are read as before, by the generic reader.
- EIS: read `impedance' (Ω)` and `impedance'' (Ω)` as the real and imaginary part, and text tables aligned with a
  varying number of tabs (bdc_000426).
- EIS: **wrong values fixed.** Headers such as `Z' (Ω)`, `-Z'' (Ω)`, `Z (Ω)` and `|Z|` were matched without their primes
  and bars, so the modulus could be read as both the real and the imaginary part, without a warning. This affected NOVA
  text exports and every table with a bare `|Z|` column and a phase (bdc_000217). Convert such files again.
- EIS: a phase stored as `-Phase` is negated, and `°` in the header counts as degrees.
- EIS: impedance columns that a spreadsheet program turned into dates or times are refused with a clear message; a
  polars error was raised before (bdc_000402).

## 0.7.18 - 2027-01-01

- BioLogic: a text export with the absolute clock in `time/s` (BT-Lab, bdc_000100) lists its own headers in the report
  (`raw_columns`, `mapped_columns`). They named `Absolute Time` and `test_time_s` instead, two columns the file does not
  have, so the source of the time was missing from the list. The values read are unchanged.

## 0.7.17 - 2026-12-26

- `chroma`: read the loop counter (`loop_index`), the step type as the tester names it (`step_label`) and why each
  step ended (`step_end`), from `Loop`, `Step Mode` and `Status`.

## 0.7.16 - 2026-12-25

- `autolab`: Metrohm Autolab NOVA exports (bdc_000441), both the impedance sweeps and the charge and rest records
  around them. `zahner`: Zahner Thales ASCII impedance lists (bdc_000080); harmonic records after the spectrum are
  left out and their lines reported (`eis-thd-section`).
- `hioki`: impedance logs of the Hioki BT4560 (bdc_000050), recognised by their measurement columns.
- `scienlab` reads the `.mf4` recordings of Keysight Energy Storage Discover without a profile (bdc_000078): voltage,
  current and the chamber temperature. The report lists the channels that are not read. The time column of an MDF 4
  file is named `Test Time [s]`, so it is no longer mapped to the step time as well. The `mdf` extra accepts `asammdf`
  from 8.1.2 on, which also runs with numpy 1.26.
- Gamry impedance `.DTA` files (bdc_000402) and Digatron EIS exports (bdc_000016) are detected by their instrument;
  they were read as generic tables.
- Arbin ACIM tables use the recorded `Zreal` and `Zimg` instead of rebuilding them from `Zmod` and `Zphz`.
- BioLogic `.mpr` GEIS files with monitoring rows are read like their `.mpt` text; an `.mpr` layout galvani does not
  know is reported as unsupported.
- BioLogic `.mpr`: the columns for step time, temperature and working-electrode energy are read (bdc_000394). A file
  that stores charge steps but no current gets the average current EC-Lab writes as `<I>/mA` in the `.mpt` text
  (bdc_000370); the provenance says so.
- Chroma Battery Pro: the signed current is described once in the provenance (it was listed as read and again as signed).
- ZKETECH: the sign of a discharge test is recorded on `Cur(A)`; its explanation was listed as a column of its own.
- Clock-divergence events of a source without record numbers name their records by row (`record_index_basis: row`).

## 0.7.15 - 2026-12-20

- Record the actual final sample of a temperature onset and keep unspecified auxiliary sensor locations unknown.

## 0.7.14 - 2026-12-17

- Classify Arbin step and cycle summaries separately and exclude them from measurement reads.
- Keep Neware rows in source order. Report record-number jumps, equal timestamps
  and backward time separately. Include source locations and truncation information
  with suspected sampling gaps.

## 0.7.13 - 2026-12-14

- `read_procedure` reads Maccor procedure files (XML, `<MaccorTestProcedure>`): each step's type, control mode
  and set point, limits, end conditions with the step each goes to, and report intervals, every value with its
  text and BDS's reading of it. `detect_kind` returns the new kind `procedure` for them (it reported
  `unsupported`), `batch_convert` writes them as `<name>.procedure.json`, and `explain` and `doctor` name them.
  Fixtures: two procedure files from TRI's beep (Apache-2.0).
- When a status or mode column sets the current sign, the conversion report lists each of its values with what
  BDS read it as (`metadata.current_sign_normalization.direction_labels`): a Maccor `Md` column gives `C`
  charge, `D` discharge, `R` rest, and leaves `O` and `SBr` unclassified. Before, a reader saw that `Md` set the
  sign but not what its letters mean.

## 0.7.12 - 2026-12-14

Fixes from a local Battery Context run over Battery Data Commons datasets.

- `write_export` writes data returned by `read_with_report` with its conversion report beside it; the report
  records the SHA-256 of the written file (`metadata.output_sha256`, also set by `convert`). `read_with_report`
  takes the current sign of such an export from its report while the SHA-256 matches. Before, a charge-positive
  Arbin read lost its sign evidence once written to Parquet, and the export was reported as unverified
  (LG HG2 endurance runs, bdc_000250).
- BT-Lab and EC-Lab text exports saved with a `.txt` name are read like `.mpt`, recognised by their first line.
  They were read as 0 rows (bdc_000100, LG M50T and Samsung 30Q).
- A BT-Lab header that reads `Acquisition started on : Date Not Found - Start set to <date>` gives the start
  BT-Lab set as the clock origin (`metadata.biologic_acquisition_start_set_by_software`). Such a file was refused
  and fell back to the generic reader with no test time (bdc_000100, `M50_50SOC_30deg_cell2_test109_CF8.txt`).
- Maccor text exports that group `Rec` in thousands (`1,000`) are read: the decimal mark is inferred from the
  measured values when the profile gives none (`metadata.decimal_separator_inferred`). The BioLogic reader uses
  the same rule (bdc_000154, bdc_000272).
- Digatron EIS exports are read: `ActFreq`, `Zreal1` and `Zimg1` (Im(Z)), with the units recorded as assumed
  (bdc_000016).
- `detect_kind` reports a table with impedance columns but no positive frequency as unsupported, not EIS: the
  Digatron test-section summary beside the EIS exports holds zeros and no spectrum (bdc_000016, `3541_TS003152.csv`).
- Digatron message records (`Status` MSG) with no frequency or impedance are left out of an EIS read and reported
  (`eis-digatron-messages`, with their rows); before, they stopped the read (bdc_000016, `3576_EIS00006.csv`).
- `cadex`: Cadex graph data in tab-separated text (CALCE CS2 cells, bdc_000002). `Time` is in minutes and
  `Capacity` is a percentage of the rated capacity, not mapped.
- A percentage column (`Capacity (%)`) no longer matches a quantity alias by name alone.

## 0.7.11 - 2026-12-14

- `detect_kind` reports Nebula BTS workbooks, Solartron MultiStat workbooks and ZKETECH EB Tester Software CSV as
  time series. In 0.7.10 it returned `unknown` for them (except English Nebula exports, reported as NEWARE record
  sheets), although `read` handles them, so callers that route by data kind skipped those files.
- The Nebula reader stores the name of the record sheet in `metadata.sheet_name`, like other single-sheet readers.
- `io.excel_sheet_names` reads the sheet list of an `.xls` workbook without parsing its sheets.

## 0.7.10 - 2026-12-13

- Six adapters for testers listed in Battery Data Commons, each checked against the tester documentation where it
  is published and against complete public exports. Each reads the raw export as the instrument software writes it
  and declares the source's current-sign convention with its basis:
  - `nebula`: Nebula BTS workbooks with Chinese or English names (bdc_000409). The record layer is read; the
    per-step counters of the last record of every step are checked against the step layer
    (`metadata.nebula.step_capacity_check`, 0 mismatches over 141 steps of a full HPPC file).
  - `zketech`: EB Tester Software CSV (EBD-A20H; bdc_000050, bdc_000402). `Cur(A)` is a magnitude, signed by the
    `D-`/`C-` test mode.
  - `bitrode`: VisuaLCN CSV (FTV; bdc_000011, bdc_000012). Signed current is checked against `Mode`; charge and
    discharge counters run over the test, and discharge counters recorded as negative are reported as magnitudes.
  - `chroma`: Battery Pro CSV (17020; bdc_000441). `Current(A)` is signed from `Step Mode`, or from `Power(W)`
    for waveform steps; records where the two disagree are counted (`metadata.chroma`). `Capacity(Ah)` and
    `Energy(KWh)` become per-step charge and discharge counters.
  - `solartron`: MultiStat workbooks (1470E; bdc_000389). All data sheets of the `File List` are read in order;
    a surface area other than 0 or 1 stops the read.
  - `elektro-automatik`: EA Power Control logs (EA-PSB 10000; bdc_000397), with units stripped from each value and
    checked per column.
- Gamry `CORPOT` curves are read as open-circuit records with zero current. Overload flags in `Over` are counted
  per position (`metadata.gamry_overloads`); auxiliary-input flags (position 11) alone do not mark a record.
  `io.gamry_power_tag` is renamed `io.gamry_curve_tag`.
- Zahner Thales `.ism` binary spectra are refused with a message that names the ASCII list to read instead.
- Columns stated in kWh (`Energy(KWh)`) are converted to Wh; they were read as Wh before.
- A profile may give `current_sign_basis` with `raw_current_sign`; the basis is recorded as the evidence of the
  current-sign normalization. A sign the user declares still takes precedence over the adapter's.
- `io.excel_sheet_names` is public and closes the workbook it opens.

## 0.7.9 - 2026-12-09

- Arbin MITS Pro CSV exports with spaced headers (`Test Time (s)`, shared with Novonix and others) are detected as
  Arbin by their `TC_Counter` and `ACR (Ohm)` columns. The generic adapter read them before, so the current-sign
  convention was `unknown` and the current kept unverified. All 18 files of Battery Data Commons bdc_000083 (Zenodo
  13836819) are now Arbin, with charge-positive current from the adapter; the voltage check agrees (99.4 % of
  63,454 adjacent pairs in one pulse file). No other fixture or local real file changes detection.
- Arbin's DC `Internal Resistance (Ohm)` maps to `internal_resistance_ohm` ahead of the AC `ACR (Ohm)` column, which
  is empty in that public pulse-test export.
- `read_cycle_summary` reads instrument totals from native Neware `Cycle` worksheets, including summary-only
  workbooks, with row provenance, units, duplicate cycle IDs and clock bounds; author worksheet mappings are opt-in.
  The 89 reported totals of the Neware pack workbook (bdc_000396, Zenodo 17459188) are read beside its 47,650
  samples.

## 0.7.8 - 2026-12-06

- Read verified BioLogic PEIS version 11 `.mpr` exports with temperature and
  working-electrode energy. Report zero-record acquisitions explicitly. The
  reader was checked against all 220 native PEIS files in `bdc_000394` (#87).

- Digatron CSV exports are read by a `digatron` adapter. The information block is kept in
  `metadata.source_context`; `Prog Time`, `Step Time`, `Step`, `Cycle`, `Voltage`, `Current`,
  `Watt` and `LogTemp001` (channel T1, read as degrees Celsius) are mapped only with the units
  checked on public exports, and any other unit stops the read. Charge and discharge capacity and
  energy per step come from the running counters `AhAccu` and `WhAccu`, each step checked against
  the integral of current or power (`metadata.digatron.counter_checks`). Columns without a name
  and the programme-start placeholder record are reported, not read. The exported current is
  kept as measured (charge positive) and counted against `CHA`/`DCH`; the status `PAU` is read
  as rest.

- NEWARE clock reports identify record-sheet headers in `metadata.source_columns`
  and trace generated clock columns to their inputs in `metadata.derived_clock_columns`.
  Older consumers can still read `metadata.raw_columns` as the adapter's input
  frame column list.

- Time-series reports record the requested and effective current signs and the
  evidence used. An unverified conversion retains measured current values and
  reports `current-sign-unverified` in its JSON validation findings. The
  adjacent-sign check reports evenly split evidence as inconclusive (#71, #78).

- Run warn-only sampling checks on positive time intervals when equal source
  timestamps are the only non-increasing intervals. Preserve the recorded
  timestamps and row order (#85).

- Score Excel sheets from a row sample and read the selected sheet in full.
  Preserve the existing refusal for ambiguous selections (#83).

- Document verified, unchanged tester exports as the scope of automated
  processing. Require explicit mapping for the audited laboratory-system CSV
  by removing its generic `Battery voltage [V]` alias (#84).

## 0.7.7 - 2026-12-05

- Retain both directional capacity or energy columns when an explicit source
  state splits a shared instrument counter. A direction without measurements
  stays null and the original counter is preserved (#41).
- Preserve source time ties and report genuine reversals separately. Recognize
  explicit unit suffixes and datetime headers, decimal-comma EIS layouts and
  measured NEWARE Detail clocks. Ignore terminal empty EC-Lab text fields
  without dropping real measurements (#44, #48, #49).
- Read linked BioLogic EC-Lab and banked BT-Lab tests with source metadata and
  separate time series, spectra and acquisition monitoring. Recognize actual
  EA-PSB measurements with explicitly recorded units (#51, #55, #56).
- Prefer the changing Maccor cell-cycle counter when a matching export has a
  flat procedure counter. An explicit profile can select the procedure counter
  and both raw columns can be retained (#54).
- Document the cross-tester audit and reproducible input hashes for 142
  distinct Battery Data Commons records (#53).

- NEWARE record workbooks with a calendar clock and a separate instrument
  `Record Time(h:min:s.ms)` retain their records when the clocks disagree within
  a step and the step clock and boundaries are usable (#40). Capacity integration
  prioritizes the measured step clock. The table preserves both raw clocks.
  `neware_record_timing` in the JSON report identifies the timing sources,
  affected record pairs and unverified step transitions.

- NEWARE record workbooks: a step whose capacity could only be taken from counter
  increments, because the clock left no timed interval, is reported as `counter_only`
  instead of `counter_assisted`; a file in which no step was checked independently is
  `counter_only`, and one in which only some were is `partial`. The file status takes
  its weakest step: before, one counter-assisted step made the file `counter_assisted`
  even when other steps could not be compared at all (SDSU `US06-DSSL.xlsx`: 20 of 22
  steps; `DST-DSSL.xlsx`: 1 of 3); such files are now `partial`. A file whose steps are
  all checked, some with counter help, stays `counter_assisted` (SDSU HPPC, UDDS). The report counts
  `counter_only_steps`, and the read warns how many steps were not checked
  independently (#38).
- NEWARE record workbooks always export `Source Time Tie` and the workbook's raw clocks
  (`Source Elapsed Time`, `Source Wall Time`, `Source Step Time`), with the tie flag false
  when nothing ties. Before, these columns appeared only when a workbook had a tie, so
  workbooks of one layout could export different columns (#38).
- NEWARE record workbooks keep what the other sheets say. The `unit` and `test` cells,
  the programmed step plan, the instrument's step and cycle summaries, the event log and
  the idle records of the main workbook and of every continuation workbook are kept as
  written, each value with its file, sheet, row and column, in `metadata.source_context`. That
  section is written in the JSON conversion report beside the export (#36).
  - Each workbook of the test is listed with its SHA-256 and role (`main` or
    `continuation`), and named by its file name (or, when names repeat, its path
    relative to the workbooks' common folder), never an absolute path, so the
    section is the same on any machine.
  - Repeated information lists the locations of its copies. Conflicting values retain
    both locations and emit a warning. Tables preserve source headings and column positions.
  - `clock_offsets` records differences between matched events. The first step onset
    is one hour ahead of the corresponding sample in the SDSU HPPC workbook
    (Zenodo 22648518). Differences between workbook endpoints and recorded samples
    appear separately as `clock_landmark_differences`. The recorded times are preserved.
  - User metadata cannot replace `source_context`, `step_capacity_check` or
    `neware_timestamp_ties`. Any export whose report holds one of them gets the JSON
    report.
- NEWARE exports with `Record Number`, `Step Name` and `Record Time(h:min:s.ms)`
  preserve source record IDs, step types and fractional step time. When the finer
  step clock corroborates the within-step intervals, the capacity comparison uses it
  directly and reports its source column. The test-wide timestamp retains its own
  recorded precision.
- NEWARE record workbooks: each record row's cycle, step index, step number and step type
  from the `step` sheet are now matched by order. A run of records starts wherever the
  record sheet's step type changes or its time in step goes back. When the runs and the
  step rows are as many and have the same types, the k-th run is the k-th step. Before,
  rows were matched by wall clock only. A step sheet whose dates were an hour ahead of the
  record sheet's (another time zone, or daylight saving) gave each row the numbers of
  another step: rests were read as pulses and pulses as rests, with no warning.
  - The step sheet's row order is checked against record runs and available identifiers.
    A wall-clock fallback requires complete, unique assignments in order.
  - The metadata says how the rows were matched (`step_context_alignment`: `order`,
    `date` or `refused`), and a refused join is a read warning.
- NEWARE record workbooks reconcile elapsed, wall and step clocks at their encoded precision.
  Finer wall-clock intervals can be retained when the step clock corroborates them.
  Equal source timestamps are preserved in record order and flagged. The report
  compares integrated current over timed intervals with instrument capacity counters
  and can supplement intervals with unresolved timing using same-step counter increments.
  An unresolved clock conflict stops the read. Capacity mismatches retain the data
  and flag the affected step in both modes. NEWARE record-workbook conversions
  automatically write a JSON report with affected row ranges and clock-tie pairs.
- NEWARE workbook headers that state their unit twice, as BTS exports write them
  (`Voltage(V)(V)`, `Current(A)(A)`), are read with the unit once. Such files were refused
  before: no voltage or current column was found.
- Headers made of a quantity symbol, an optional qualifier and a base unit, joined by
  underscores, as scripts and models export them, are read:
  - `t_s` as test time, `I_A` and `I_exp_A` as current, `V_V`, `U_V` and `V_meas_V` as
    voltage, `T_degC` as temperature T1, with the stated unit recorded as the source unit;
  - a qualifier that does not say measured (`V_sim_V`, `I_model_A`) is never read;
  - two measured headers for one column are left to a profile;
  - existing aliases still come first.

## 0.7.6 - 2026-12-02

- The `eis-source` record of a file whose frequencies come from a `frequencies.csv`
  lookup or whose impedance is written as complex values (`IMPEDANCE_VALUE`) names the
  file's own columns (`FREQUENCY_ID`, `IMPEDANCE_VALUE`) and says how BDS made
  `Frequency_Hz`, `Zre_exp_Ohm` and `Zim_exp_Ohm` from them (`generated`). Before, it
  named BDS's own columns as the source and took the units from their names, so the
  units were reported as read from a header (`header`) when no header states them;
  they are now `assumed` unless declared. For the same reason, a declared
  `frequency_unit` or `impedance_unit` for such a file was refused as contradicting a
  header; it is now applied.
- Complex values written as `a+-bj` are read.
- `eis-source` records `outputs`: for each of `Frequency_Hz`, `Zre_exp_Ohm`,
  `Zim_exp_Ohm`, `-Zim_exp_Ohm` and `Phase_exp_deg`, the columns it came from, how,
  and whether it was read, converted, looked up, parsed or computed. For a magnitude
  and phase table the real and imaginary parts are computed and the phase is read
  (or converted from radians); for a cartesian table the phase is computed.
- A file that gives the impedance both as complex values (`IMPEDANCE_VALUE`) and as
  `Zre_exp_Ohm` / `Zim_exp_Ohm` columns keeps its own columns when the two agree and
  is refused when they disagree. Before, the parts of the complex values replaced the
  file's columns without notice.

## 0.7.5 - 2026-12-02

- Slash-separated dates without a declared `date_order` are read in the order the file
  shows. A value above 12 in the first field means day-first, in the second field
  month-first; when every day and month is 12 or less, the reading whose wall-clock step
  agrees with the elapsed test time where the date changes between consecutive records is
  used. Each inference is an info issue (`date-order-inferred`) with its evidence, and
  `report.metadata["date_order"]` records the order and how it was settled. A file that
  cannot settle the order is still read month-first, now with a `date-order-ambiguous`
  warning issue as well as the text warning; dates that fit no single order give
  `date-order-inconsistent`. Before, such dates were always read month-first, so a
  day-first file with no day above 12 got wrong timestamps with only a text warning.
- Other columns that look like cycle counters beside the one read as `cycle_index` are
  reported: `cycle-column-constant` (warning) when the chosen column holds one value while
  another counts up, as with Maccor's `Cycle P` and `Cycle C`; `cycle-column-alternatives`
  (info) otherwise. The chosen column is not changed; a profile that names
  `columns.cycle_index` skips the check.
- Temperature columns that no alias or profile names are mapped from words in their
  headers: `cell`, `surface`, `battery`, `can`, `skin`, `body`, `tab` or `case` to
  `temperature_t1_deg_c`, `chamber`, `ambient`, `oven`, `climate`, `environment`, `room`,
  `air` or `enclosure` to `ambient_temperature_deg_c`. Each is recorded as
  `temperature-role-from-header` (info) and in the column provenance; a role already filled
  is left alone, and two headers claiming one role map neither
  (`temperature-role-ambiguous`, warning).
- These findings are validation issues in `read_with_report`, `convert` and the commands
  built on them, so pipelines can branch on their codes.

## 0.7.4 - 2026-12-02

- A declared `phase_unit` that contradicts a phase column labelled in degrees or
  radians (`Phase(rad)`, `Phase_deg`) is refused, as a contradicting frequency or
  impedance unit already was; before, the declaration silently replaced the
  labelled unit. A labelled header is recorded as the unit's source
  (`phase_unit_source: header`) even when a matching unit is also declared.

## 0.7.3 - 2026-12-02

- Read temperature columns recorded in kelvin. A header that names a known temperature
  column with a kelvin unit (`Temperature_K`, `Temperature (K)`, `Temperature[K]`,
  `Temperature/K`, `Temperature (kelvin)`) is mapped to the same canonical column as its
  Celsius form, and its values are converted by -273.15; the column's provenance records
  `source_unit="K"` and the transform. Before, such a header was left unmapped, and a profile
  that mapped one to a Celsius column kept the kelvin values as degrees Celsius.
- A temperature column whose stated unit is neither Celsius nor kelvin (for example
  `degF`) is kept as recorded, with a warning naming the column and its unit, instead of
  being treated as Celsius without notice.
- EIS conversion accepts declared units for headers that name none:
  `frequency_unit` (Hz, kHz, MHz, mHz) and `impedance_unit` (Ohm, mOhm, kOhm, or
  area-specific Ohm*cm2, mOhm*cm2, kOhm*cm2 with `electrode_area_cm2`). Values are
  converted to Hz and ohm before the table is written. A declaration that contradicts
  a labelled header is refused. CLI: `--frequency-unit`, `--impedance-unit`,
  `--electrode-area-cm2`.
- `convert_eis` reports record how each file was read: an `eis-source` info issue
  (columns, cartesian or polar form, stored imaginary sign, units and where they came
  from, conversion factors) and, when a `frequencies.csv` lookup supplies the
  frequencies, an `eis-frequency-lookup` info issue with its name and SHA-256.
- A `frequencies.csv` lookup that is missing, or that gives no value for an identifier
  in the impedance table, is refused with a message that names the lookup.
- `ValidationIssue` has an optional `details` mapping for structured information. It
  is omitted from `to_dict()` when unset.

## 0.7.2 - 2026-11-28

- Avoid identifying generic cycling exports as Arbin based only on shared
  time, cycle and step headers. Arbin detection still recognizes its
  format-specific header signatures.

## 0.7.1 - 2026-11-26

- Fix BDF labels written by `--target bdf` (and shown by `inspect --target bdf`):
  - the cycler step column is written as `Step ID`, not `Step Count / 1`. BDF defines
    `Step Count / 1` as a counter that never repeats, but cycler step columns (Arbin
    `Step_Index`, NEWARE/Maccor `Step ID`, BioLogic `Ns`) recur every cycle;
  - the source record index is written as `Record Index / 1` instead of
    `Step Index / 1`, which is not a BDF label;
  - temperature channel T1 is written as `Temperature T1 / degC` instead of
    `Surface Temperature T1 / degC`, which is not a BDF label.
- Reading accepts the new labels as well as the previous ones, so files written by
  0.7.0 and earlier still load.
- Fix `bds validate` / `validate_file` rejecting files written by `--target bdf`
  ("Missing required column test_time_s"): BDF labels, including those written by
  0.7.0 and earlier, are mapped back to the canonical columns before validation.

## 0.7.0 - 2026-11-15

- **Breaking:** rename the Python package and source directory to
  `battery_data_steward`. Update imports and module commands to the new namespace;
  the previous namespace is no longer shipped. The `bds` import alias and command
  remain available and use the same public objects as the canonical package.
- Rename the public base exception to `BatteryDataStewardError`; existing specific
  exception names and their behavior are unchanged.
- Write `battery-data-steward-export-v1` as the report's `export_format` identifier.
  Export columns, schema versions, numerical values, and validation rules are
  unchanged. Use `bds`, `battery-data-steward`, or `battery_data_steward` for the
  default export target; obsolete product-name aliases are removed.
- Update notebooks, documentation, package metadata, typed-package markers, tests,
  and CI/release wheel checks to use the Steward namespace.
- Consumers with direct imports from BDS 0.6.x must migrate before upgrading.
  Battery Feature Lab 0.9.0 remains pinned to BDS 0.6.x; its EIS imports and
  dependency constraint need a coordinated update for BDS 0.7.x.

## 0.6.0 - 2026-11-15

- Add two non-mutating signal screens, run during conversion, inspection, explain and audit
  (`battery_data_standard.signal_screens`):
  - **Clock divergence**: compares `unix_time_s` with `test_time_s` between consecutive records
    and reports where the wall clock advanced more than the test clock (`uncounted-wall-time`, e.g.
    a suspended test) or less (`test-time-exceeds-wall-time`, e.g. a clock correction; about one
    hour is marked as a possible daylight-saving shift). The threshold is the larger of 120 s and
    twice the wall clock's resolution.
  - **Temperature excursions**: abrupt steps per temperature channel (at least 5 °C in runs of
    changes each at least 0.5 °C and 0.05 °C/s), paired with the step that returns the channel,
    merged across channels that step together, with the record interval, steps and the voltage
    and current change at the onset (`abrupt-temperature-excursion`).
  Results are in report metadata (`clock_divergence`, `temperature_excursions`) and in
  `InspectionReport` / `ExplainReport`; events are warning-level validation and audit issues and
  never make a table invalid. No sample is changed or masked.
- On the Chen et al. (2020) LG M50 files (Zenodo 4032561): the three 45 min suspensions in the
  rest after the C/10 discharge are found at the same records as the reference analysis, and all
  nine temperature episodes (three per cell, both channels) are found; seven have identical record
  intervals and two include one more sample that is part-way through a two-sample onset or
  recovery, which the reference analysis's fixed 20 °C limit excluded.
- Audit scores of files with such events fall by 5 points per issue code, as for other warning-level
  audit issues.
- Fix exports losing the day/month order of slash- and dot-separated dates. The export copied the
  source text (`06/02/2019 23:58`, parsed as 6 February with `date_order="dayfirst"`), so any reader
  without that profile, BDS included, read it month-first (2 June) and the re-read wall clock jumped
  by about a month at each change of day. Such text is now written as ISO 8601 rendered from the
  parsed timestamp (`2019-02-06T23:58:00`) in every target that writes the date column
  (`iso_date_time_from_unix`; report metadata `export_date_time`). Year-first text is unchanged,
  naive text stays naive, and text with an explicit zone is written in UTC with `Z`. Found when BFL,
  reading a BDS export of the Chen et al. (2020) files, reported month-long suspensions at midnight.

## 0.5.0 - 2026-10-29

- **Breaking:** Python 3.11 or newer is required (see the last entry below).
- Fix EIS normalization dropping source columns. `read_eis`, `convert_eis` and
  `normalize_eis_frame` kept a non-impedance column only when its name contained one of
  ten tokens (SOC, temperature, voltage, current, time, cycle, cell, battery, measure), so
  spectrum identifiers, excitation amplitude, instrument, protocol and sequence columns were
  silently removed and a multi-spectrum table lost which spectrum each row belonged to. Every
  column other than the frequency/impedance inputs is now kept with its parsed type. A source
  column named like a generated column (`-Zim_exp_Ohm`, `Phase_exp_deg`) is omitted only when
  its values equal the generated ones; otherwise it is kept as `raw:<name>` with a warning.
- Fix EIS normalization failing with a Polars `ComputeError` when a column is empty in the
  first 100 rows and filled later. The output is now assembled column by column from the
  parsed table instead of from per-row dictionaries.
- Sort EIS output by frequency with a stable sort, so rows with equal frequency (for example
  from different spectra) keep their source order and repeated conversions are identical.
- Add advisory physics-informed inspection: unapproved candidate columns for
  unknown headerless tables and non-mutating power/capacity consistency screens
  for independently sourced measured fields. No automatic column assignment
  or conversion acceptance is introduced.
- Stabilize one-based positional field labels across Polars/pandas versions
  for unlabeled CSV inputs, and correct the two-row headerless regression mapping
  (time/voltage/current columns 4/9/10).
- Require Python 3.11 or newer. `reportlab`, a core dependency, installs Pillow, and the
  fixes for the Pillow advisories reported by `pip-audit` (Pillow 13.0.0) require Python
  3.11. On Python 3.10 users could only install a vulnerable Pillow, and the 3.10 CI jobs
  failed the dependency audit. Removed 3.10 from the CI matrix and classifiers, moved the
  ruff and mypy targets to 3.11, and applied the two resulting `datetime.UTC` lint fixes.

## 0.4.0 - 2026-10-14

- Rename the project and PyPI distribution to Battery Data Steward
  (`battery-data-steward`) and position it around inspection, quality assurance,
  and evidence-aware preprocessing.
- Preserve `bds`, the `battery_data_standard` module, public exception classes,
  schema versions, and serialized export identifiers for compatibility.
- Update installation guidance, optional-extra errors, CLI branding,
  integration documentation, and the example notebook.
- Document PyPI publishing migration and distinguish current capabilities from
  planned research-readiness assessment. The new distribution must be published
  before its PyPI installation command is available.

- Follow up on preprocessing integrity: count only eligible interpolations
  against row limits, preserve interpolation dtypes, and report partial repairs.
- Align explain sampling defaults with conversion; report boundary-skipped points.
- Skip and report empty/repeated-header EIS rows; expose explicit phase units and
  warn for unspecified units. Preserve per-sheet batch results across failures.
- Remove first-letter current-state guesses; warn when source power is preserved
  after current-sign changes.
- Fix formatted duration scaling, extended durations, legacy microamp decoding,
  dotted dates and configurable slash-date ordering.
- Preserve and split undirected accumulators by explicit status; remove incorrect
  BioLogic flag/capacity fallbacks and support NEWARE Chinese headers/states.
- Require explicit mappings for headerless wide inputs and explicit multi-channel
  workbook selection. Reject ambiguous comma numeric strings.
- Use discharge-positive current by default for PyBaMM conversion targets.
- Require declared reset semantics for capacity totals and use one-pass repeated
  step detection rather than a full table scan for every cycle.

- Compute derived power after current-sign normalization.
- Change conversion and batch sampling defaults to warning-only; interpolation
  requires explicit opt-in and skips known cycle/step boundaries and timer resets.
- Honor explicit EIS degree/radian phase units; conventional unitless phase
  headers use degrees rather than guessing from value magnitude.
- Reject nonempty invalid EIS source rows instead of silently writing a partial spectrum.
- Reject empty EIS tables and unsupported EIS schema versions during validation.

- Write the Unicode milliohm regression fixture explicitly as UTF-8 for Windows.

- Added the unified `bds inspect` command and `bds.inspect()` API for
  non-mutating single-file detection, mapping, validation findings, and next
  steps.
- Added bounded inspection findings plus JSON, HTML, Excel, and PDF inspection
  report writers. Target output is explicitly labeled as a mapping preview, not
  a conformance result.
- Kept `doctor` and `explain` behavior and public APIs compatible.

## 0.3.1 - 2026-06-10

- Removed notebooks that contained local/private path outputs.
- Updated release metadata and public version checks for the 0.3.1 release.

## 0.3.0 - 2026-06-10

- Added Repower and PEC public fixture coverage.
- Added current-sign sanity and step/cycle semantic diagnostics to conversion
  metadata and audit reports.
- Switched current-sign sanity to an opt-in adjacent-point check for files that
  need extra sign review.
- Added a fixture contribution guide for privacy-preserving regression files.
- Added `bds doctor`, adapter `evidence_tier` metadata, and ambiguous
  temperature-semantics warnings.

## 0.2.2 - 2026-06-05

- Added Arbin auxiliary temperature aliases for encoded `Aux_Temperature(... )_1`
  workbook headers so they export as `Ambient Temperature (degC)`.

## 0.2.1 - 2026-06-04

- Added `bds explain` diagnostics and report writers for JSON, HTML, Excel, and
  PDF outputs.
- Added `report_path="auto"` and regular time-sampling gap diagnostics for
  conversion reports.
- Added public API exports for export frames, file validation, and report-writing
  helpers.
- Improved audit filtering, optional-column scoring, data-kind detection aliases,
  and current-sign evidence reuse.

## 0.2.0 - 2026-06-01

- Added export targets for DuckDB, Polars, cellpy, BEEP, PyBaMM, PyProBE, and Battery Archive workflows.
- Added `bds audit` and API support for intake quality scoring across raw folders.
- Added Repower and PEC adapters, BioLogic `.mpr` support through the optional `mpr` extra, and Gamry `.DTA` EIS reading.
- Lowered the supported Python floor to Python 3.10 and expanded CI coverage to Python 3.10 through 3.13.

## 0.1.2 - 2026-05-30

- Documented how to preserve raw current sign and apply explicit time-axis
  repairs for real experimental datasets.
- Documented how to display user-facing export labels such as `Test Time (s)`,
  `Voltage (V)`, and `Current (A)` from the internal normalized dataframe.
- Added Arbin Excel workbook hardening so `Channel_*` sheets are preferred
  over duplicate/raw `RawData_*` sheets during automatic time-series reading.
- Added EIS Excel workbook hardening for Arbin/Gamry-style `ACIM_*` sheets
  with `Freq`, `Zmod`, and `Zphz` magnitude/phase columns.
- Added MATLAB vector mapping improvements for Novonix-style
  `CurrentData`/`VoltageData`/`TimeData` files and struct fields such as
  `Dataset.U` and `Dataset.I`.

## 0.1.1 - 2026-05-27

- Improved CSV header detection for Novonix exports that place protocol and
  step-limit sections before the `[Data]` table.
- Preserved Novonix attribution for files with `Date and Time`, `Run Time (h)`,
  `Step Time (h)`, `Current (A)`, and `Potential (V)` columns after a structured
  preamble.

## 0.1.0 - 2026-05-01

- Published the initial public package for battery cycler data conversion.
- Added the `battery_data_standard` Python package and the `bds` import alias.
- Added the `bds` command-line interface for format detection, conversion, validation,
  schema inspection, and batch processing.
- Added adapters for NEWARE, Arbin, Maccor, BioLogic, Novonix, BaSyTec, LANDT,
  and generic tabular exports.
- Added support for CSV, text, Excel, MATLAB, and Parquet input families where
  time, voltage, and current data can be mapped to the standard schema.
- Added standardized BDS time-series outputs with validation reports,
  column provenance, source metadata, and optional sidecar reports.
- Added EIS detection, reading, conversion, and validation entry points.
- Added archive-aware batch conversion with JSONL manifests for directories and
  supported archive files.
- Added step-level and cycle-level summary helpers for normalized time-series
  data.
- Set the normalized current convention to charge-positive and discharge-negative
  by default.
