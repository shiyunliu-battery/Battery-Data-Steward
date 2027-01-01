# Supported Formats

Support tiers describe project validation scope. They do not imply vendor
certification, complete coverage of every export option, or compatibility with
all historical cycler software versions.

## Adapter Matrix

| Cycler id | Display name | Input suffixes | Unsupported suffixes | Support tier | Evidence tier | Scope |
| --- | --- | --- | --- | --- | --- | --- |
| `neware` | NEWARE | `.csv`, `.txt`, `.tsv`, `.xlsx`, `.xls`, `.mat`, `.parquet` | none declared | `fixture-backed` | `public-fixture-backed` | Common NEWARE tabular exports, including flat files and workbook-style data where columns can be mapped to canonical time-series fields. |
| `arbin` | Arbin | `.csv`, `.txt`, `.tsv`, `.xlsx`, `.xls`, `.mat`, `.parquet` | none declared | `fixture-backed` | `public-fixture-backed` | Common Arbin tabular exports and charge-positive current convention handling. |
| `maccor` | Maccor | `.csv`, `.txt`, `.tsv`, `.xlsx`, `.xls`, `.mat`, `.parquet` | none declared | `fixture-backed` | `public-fixture-backed` | Common Maccor tabular exports, including files with metadata preambles. The mode letters under `MD` split a shared `Capacity` and `Energy` counter into charge and discharge. |
| `biologic` | BioLogic | `.mpt`, `.mpr`, `.txt`, `.csv` | none declared | `fixture-backed` | `public-fixture-backed` | EC-Lab and BT-Lab text exports, also when saved under another name than `.mpt`, plus binary `.mpr` through the optional `mpr` extra (`galvani`). An `.mpr` that stores charge steps but no current gets the average current, as EC-Lab writes `<I>/mA`. |
| `gamry` | Gamry Framework curves | `.dta` | none declared | `fixture-backed` | `unit-test-backed` | Gamry Framework `.DTA` time-series curves: `PWR800_CHARGE`, `PWR800_DISCHARGE` and the open-circuit potential curve `CORPOT`, which has no current column and is read with zero current; impedance files (`ZCURVE`) are read with `read_eis`. `Im` follows the anodic convention. Overload flags in the `Over` column are counted per position; flags of the auxiliary input (position 11) alone do not mark a record. |
| `repower` | Repower | `.csv`, `.txt` | none declared | `fixture-backed` | `public-fixture-backed` | Repower CSV-style exports with `Relative Time`, `Voltage(V)`, `Current(A)`, cycle, step, and status columns. `Relative Time(` or `Step State` has to be present: voltage and current headers alone are not taken for Repower. |
| `pec` | PEC | `.csv`, `.txt` | none declared | `fixture-backed` | `public-fixture-backed` | PEC CSV-style exports with total/step time, voltage/current, cycle/step, capacity, energy, and resistance columns. |
| `novonix` | Novonix | `.csv`, `.txt`, `.tsv`, `.xlsx`, `.xls`, `.mat`, `.parquet` | none declared | `fixture-backed` | `public-fixture-backed` | Common Novonix tabular exports. |
| `basytec` | BaSyTec | `.csv`, `.txt`, `.tsv`, `.xlsx`, `.xls`, `.mat`, `.parquet` | none declared | `fixture-backed` | `public-fixture-backed` | Common BaSyTec tabular exports. The net counters `Ah[Ah]` and `Wh[Wh]` are read as `source_capacity_ah` and `source_energy_wh`; `Ah-Charge` and `Ah-Discharge`, or else the signed `Ah-Step`, give the charge and discharge capacity. |
| `scienlab` | Keysight Scienlab | `.csv`, `.txt`, `.tsv`, `.mf4` | none declared | `fixture-backed` | `public-fixture-backed` | Delimited measurement reports with `Time`, `Test step`, electrical signals and instrument accumulators. `Qpos` and `Qneg` give the charge and discharge capacity; they run on from earlier tests. Pure programme markers are retained in the conversion report. MDF 4 recordings of Energy Storage Discover need the optional `mdf` extra. |
| `digatron` | Digatron | `.csv` | none declared | `fixture-backed` | `public-fixture-backed` | CSV exports with the information block (`Measurement ID`, `Circuit`, `Program`), a column row starting `Step, Status, Step Time, Prog Time` and a units row. Columns are read only with the units checked on public exports (`[ss.xxx]`, `[V]`, `[A]`, `[Ah]`, `[Wh]`, `[Watt]`, temperature channel `[T1]`). Charge and discharge throughput per step comes from the running counters `AhAccu` and `WhAccu` and is checked against the current. Columns without a name are reported, not read. |
| `landt` | LANDT | `.csv`, `.txt`, `.tsv`, `.xlsx`, `.xls`, `.mat`, `.parquet` | none declared | `fixture-backed` | `public-fixture-backed` | Common LANDT tabular exports. |
| `nebula` | Nebula BTS | `.xlsx`, `.xls` | none declared | `fixture-backed` | `public-fixture-backed` | Nebula BTS workbooks with Chinese or English sheet names: test information, cycle layer, step layer, programme, log and record layer. The record layer is read; its current is signed with discharge negative. The per-step counters of the last record of each step are checked against the step layer. The temperature channels are not mapped, because the export does not say where each sensor sits; map them with a profile. |
| `zketech` | ZKETECH EB Tester Software | `.csv` | none declared | `fixture-backed` | `public-fixture-backed` | EB Tester Software CSV with its banner block and `Time(S),Cur(A),Vol(V)`. `Cur(A)` is a magnitude; the `Mode` line gives its direction (`D-` modes discharge, `C-` modes charge). |
| `bitrode` | Bitrode VisuaLCN | `.csv` | none declared | `fixture-backed` | `public-fixture-backed` | VisuaLCN CSV with its optional `key, value` lines, a column row starting `Total Time,Cycle,Loop Counter #1` and the closing line count. `Instantaneous Amps` is signed, charge positive, and is checked against `Mode`. Charge and discharge counters run over the whole test. Auxiliary channels that hold one constant value are reported, not read; `Temperature A1` is mapped only by a profile, which says where the sensor sits. |
| `chroma` | Chroma Battery Pro and 17020 reports | `.csv` | none declared | `fixture-backed` | `public-fixture-backed` | Battery Pro CSV with the `Recipe Name`, `Lot No.` and `Serial No.` header. `Current(A)` is a magnitude, signed from `Step Mode` or the sign of `Power(W)`; records where the two disagree are counted. `Capacity(Ah)` and `Energy(KWh)` are per-step counters. Also the Detail report that opens with `Channel:`: its current is already signed, its time comes from `DWell Time(ms)` and its signed `Capacity(Ah)` is split into charge and discharge. The Step report has one row per step and is detected as `summary`. |
| `solartron` | Solartron MultiStat | `.xlsx`, `.xls` | none declared | `fixture-backed` | `public-fixture-backed` | MultiStat workbooks with a `File List` sheet and one sheet per data file, each with a `MultiStat_DCData_1.0` header block. Current is signed, charge positive, and is read as amperes only when the header's surface area is 0 or 1. |
| `elektro-automatik` | EA Elektro-Automatik log | `.csv` | none declared | `fixture-backed` | `public-fixture-backed` | EA Power Control logs of bidirectional supplies, with units inside each value and `;` or `,` separators. `I actual` is signed, negative in sink operation. |
| `cadex` | Cadex | `.txt` | none declared | `fixture-backed` | `unit-test-backed` | Tab-separated graph data with the column row `Time, Status code, Status category, Status color, Pgm code, Pgm step, ...`. `Time` is read in minutes and `mV`/`mA` in milli-units; current is signed, charge positive. `Capacity` is a percentage of the rated capacity and is not mapped. `Temperature` follows the generic rule; the export does not say where the sensor sits. |
| `autolab` | Metrohm Autolab NOVA | `.xlsx`, `.xls`, `.csv`, `.txt` | none declared | `fixture-backed` | `unit-test-backed` | Workbooks with `WE.` columns and text files with `WE(1).` columns: impedance sweeps (`WE.Z' (Ω)`, `WE.-Z" (Ω)`; in text files `Z' (Ω)`, `-Z'' (Ω)`), read with `read_eis`, and charge or rest records (`WE.Potential (V)`, `WE.Current (A)`). `WE(1).Charge (C)` is the net charge of one measurement and is read as `source_capacity_ah`. `Current applied (A)` is a set point and is not read as the current. Current is charge positive. |
| `zahner` | Zahner Thales impedance spectra | `.ism`, `.txt`, `.csv` | none declared | `fixture-backed` | `unit-test-backed` | Binary `.ism` spectra and the ASCII lists (`.txt` or `.csv`) Thales saves with them, which open with `File.......:`. The spectrum is read with `read_eis`; harmonic records after `THD-data:` are left out and their source lines reported (`eis-thd-section`). |
| `hioki` | Hioki BT4560 impedance log | `.csv`, `.xlsx` | none declared | `fixture-backed` | `unit-test-backed` | Impedance tables with the columns `Frequency(Hz)`, `R(ohm)`, `X(ohm)`, `V(V)`, `T(deg C)` and `Range(Ohm)`, read with `read_eis`. The names come from the logging software of one public dataset. |
| `generic` | Generic CSV/Excel/MATLAB/Parquet | `.csv`, `.txt`, `.tsv`, `.xlsx`, `.xls`, `.mat`, `.parquet` | none declared | `fixture-backed` | `unit-test-backed` | Generic tabular data with recognizable or profile-mapped time, voltage, and current columns. |

The runtime source of truth is:

```bash
bds formats
```

or:

```python
import bds

formats = bds.list_supported_formats()
```

## Support-Tier Definitions

`support_tier` describes the support promise. `fixture-backed` means the adapter
has representative validation coverage for the documented path. It does not
guarantee that every regional export setting, firmware version, delimiter,
language, or workbook layout is supported.

`evidence_tier` describes the public proof behind that promise. Public fixture
coverage means a reduced, anonymized source file is stored under
`tests/fixtures/<cycler>` with a manifest that exercises detection, conversion,
and validation. This is stronger evidence than an inline unit test that builds a
temporary file during test execution, because users can inspect the exact headers
and minimal raw file shape used for regression coverage.

`unit-test-backed` means behavior is covered by tests but not by an inspectable
public fixture file. `best-effort` means behavior is implemented without a
dedicated regression evidence tier.

`best_effort` is reserved for behavior that is implemented but not supported by
representative validation coverage.

## Generic Inputs

Generic conversion is appropriate when the input table contains time, voltage,
and current columns that can be recognized by built-in aliases or mapped with a
profile. Temperature columns are read in degrees Celsius; a header that states kelvin
(`Temperature_K`, `Temperature (K)`, `Temperature/K`) is converted by -273.15, and
any other stated temperature unit is kept as recorded with a warning.

Supported generic families include:

- delimited text: `.csv`, `.txt`, `.tsv`;
- Excel workbooks: `.xlsx`, `.xls`;
- MATLAB files: `.mat`, with the `matlab` optional extra installed;
- Parquet files: `.parquet`.

For automated intake, verify the provenance of the individual file. Route
processed or unverified inputs to manual mapping and review under the
[input scope for automated processing](input-scope.md).

## ASAM MDF 4 Inputs

Install the `mdf` extra to read `.mf4` files. Recordings of Keysight Energy Storage
Discover, such as BDC `bdc_000078`, need no profile: the `scienlab` adapter reads voltage
`U`, current `I` and, when recorded, the chamber temperature `ClimaTemp`. Records that hold
only a time are listed in the report, as are the channels that are not read.

For any other program, a profile names the channels:

```json
{
  "mdf_channels": {
    "voltage_v": "U",
    "current_a": "I"
  }
}
```

The two channels must provide physical values in volts and amperes on an
identical native time grid. A repeated channel name needs its zero-based
address, such as `{"name": "I", "group": 1, "index": 1}`. The conversion report
records the selected channel addresses and the MDF start time. The reader keeps
the native elapsed times, including pre-trigger samples with negative time
offsets. Source-invalid samples keep their timestamps and are null in the
canonical voltage or current column; use `strict=False, keep_raw=True` to review
the original values and invalidity flags.

## EIS Inputs

EIS routing is separate from time-series conversion. Use `detect-kind`,
`convert-eis`, `read_eis()`, or `batch_convert()` for EIS files.

Supported EIS input families include CSV/Excel impedance tables, Gamry
`.DTA` files containing a `ZCURVE` table, Autolab NOVA sweeps, Zahner Thales `.ism`
spectra and ASCII lists, Hioki BT4560 logs, BioLogic `.mpt` and `.mpr` spectra, Arbin ACIM tables, and Digatron EIS exports
(`ActFreq`, `Zreal1`, `Zimg1`). The Digatron export states no frequency or impedance unit,
so Hz and Ohm are recorded as assumed.

Thales stores a spectrum as `.ism` and can write the same points to an ASCII list of the same
name. `batch_convert()` compares the two and converts the list only; the `.ism` record is
`skipped` and names the list. Where the values differ, both are converted.

## Procedure Files

Maccor procedure files written as XML (`<MaccorTestProcedure>`, usually `*.000`) are
detected as the data kind `procedure` and read with `read_procedure` into their
programmed steps: step type, control mode and set point, limits, end conditions with
the step each goes to, and report intervals. They hold no measurements. Binary
procedure files and other testers' schedule formats are not read.

## Unsupported Inputs

Known unsupported inputs include:

- helper files such as README files, labels, datasheets, and summary
  tables that do not contain raw time-series or EIS data;
- files without enough information to map time, voltage, and current columns;
- Zahner files that end in `.ism` but are not a Thales spectrum, and `.ism` layouts other than
  the one BDS knows (read the ASCII list that Thales saves with them).

Unsupported helper files are skipped in batch mode. Single-file conversion
commands report an error when conversion cannot be completed.
