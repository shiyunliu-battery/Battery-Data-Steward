# Input scope for automated processing

Decided by the maintainer on 6 December 2026. This page sets which files BDS is
run on without a person checking the result, and what evidence a change to BDS
needs.

## The rule

Automated runs process only **tester exports**: files written by the test
instrument's own software, in the vendor's format, and unchanged after export.
Automated runs include batch replays, scheduled pipelines, coding agents, and
downstream tools that call BDS without review.

Every other file is **manual only**. A person reads it with a mapping profile,
checks the result against the publisher's documentation, and records that check.
Its output is not passed to automated downstream steps without that record.
Examples of such steps are Battery Context drafts and Feature Lab batch analysis.

When the source form of a file is unclear, treat it as manual only.

## Source forms

| Source form | Examples | Automated |
|---|---|---|
| `tester-export` | Native binaries such as BioLogic `.mpr`, Gamry `.DTA` and MDF `.mf4`. Vendor text and workbook exports such as EC-Lab `.mpt`, Arbin CSV, Maccor text with its preamble, Digatron CSV with its `Measurement ID` block, PEC split results, and NEWARE workbooks with `unit`, `test`, `cycle`, `step` and `record` sheets. | Yes |
| `lab-system-log` | Output of an acquisition system that the authors built and whose layout they set, for example the `cell_*.csv` logs in `bdc_000184` | No, until the layout is documented as fixed |
| `processed` | Renamed or reduced columns; tables re-saved by a script, for example with a pandas `Unnamed: 0` index; merged or concatenated recordings; added columns such as SOC or corrections; MATLAB, Parquet and BDF conversions, unless the instrument software writes that format itself | No |
| `summary-or-field` | Result tables such as OCV grids, HPPC resistance tables and ECM parameters; model outputs; vehicle, BMS and charger logs | No |

Decide the source form from the file itself and the publisher's documentation.
The tester named in a registry record is not enough. A record can name the
dataset's tester while the sampled file is a processed table. A record can also
name no tester for a file that is plainly a vendor export.

These features suggest a tester export:
- the vendor's preamble or metadata block;
- the vendor's sheet structure;
- a native binary format;
- vendor column names in the vendor's order.

These features suggest a processed file:
- an integer index column with a blank or `Unnamed: 0` header;
- column names chosen by the authors;
- columns such as `source`, `source_file` or `soc`;
- file names containing `processed`, `merged` or `corrections`;
- several tests in one file.

## Why

A tester export has a fixed layout for a given software version, so a reader
rule checked on one export holds for the next export from the same version. A
processed file has a layout that its authors chose. Units, current sign,
sampling, and what was cut or joined are known only from their documentation.
When BDS is taught to accept such a file automatically, it can return a table
that passes validation and is wrong:

- `bdc_000425` comes from a lab-built two-cell pack setup. It validates on `main`
  through the `Battery voltage [V]` alias, but its current sign is the reverse of
  what the publisher's README states.
- `bdc_000309` is a merged Parquet file with added SOC and corrections. It reports
  38,209,298 missing sample points. All of them lie in 17 gaps between joined
  recordings.

## Changes to BDS

- A new reader rule, alias, inference or threshold must be motivated by tester
  exports and verified on them.
- A processed file can be used to show that a change leaves it unchanged. It is
  not a reason for a change.
- A change whose only real-data evidence is processed files is not merged. The
  case is recorded for manual handling instead.
- A pull request description gives the source form of each evidence file.

## Input lists

Every input list that an automated run uses records the source form of each
file. This covers replay manifests, trial input lists and pipeline
configurations. Only `tester-export` entries run automatically.
