# Input scope for automated processing

Decided by the maintainer on 6 December 2026. This page sets which files BDS is
run on without a person checking the result, and what evidence a change to BDS
needs.

## The rule

Automated runs process only **tester exports**. Verify that each file was
written by the tester software, matches a documented or independently verified
vendor export layout, and has been unchanged since export.
Automated runs include batch replays, scheduled pipelines, coding agents, and
downstream tools that call BDS without review.

Every other file is **manual only**. Use the publisher's documentation to map
the source columns and verify units, time and sign conventions. For time series,
use an explicit BDS profile. For EIS, map the columns and units explicitly in
the manual workflow. Record the source, mapping and review before passing the
reviewed output to Battery Context or Feature Lab automation.

When the source form of a file is unclear, treat it as manual only.

## Source forms

| Source form | Examples | Automated |
|---|---|---|
| `tester-export` | Native binaries such as BioLogic `.mpr`, Gamry `.DTA` and MDF `.mf4`. Vendor text and workbook exports such as EC-Lab `.mpt`, Arbin CSV, Maccor text with its preamble, Digatron CSV with its `Measurement ID` block, PEC split results, and NEWARE workbooks with `unit`, `test`, `cycle`, `step` and `record` sheets. | Yes |
| `lab-system-log` | Output of an acquisition system that the authors configured, for example the supervisory-system CSVs in `bdc_000425` | No |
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

Verify each vendor layout against the applicable software version and export
options. Structural validation establishes that a table can be read. Source
provenance, field meanings and units require separate evidence.

In `bdc_000425`, the laboratory supervisory system exported measurements from
the power analyzer and temperature acquisition unit. The published CSV uses
discharge-positive current. An earlier BFL default run interpreted the preserved
source values as charge-positive and reported 1.86682 Ah as discharge.
With the documented source convention in the manual profile, the same samples
give 1.86682 Ah of charge. [Publisher README][pack] · [Instrumentation][pack-meta]

| Reviewed evidence file | Source form for intake |
|---|---|
| `bdc_000425` supervisory-system CSVs | `lab-system-log`. Map `voltage_v` to `Battery voltage [V]` and declare `raw_current_sign: discharge-positive` in the manual profile. |
| `bdc_000337` DLR EIS CSV with `maginaryElectricImpedance` | Unverified vendor origin. Confirm the three impedance fields and their units manually. |
| `bdc_000074` files in `raw_EIS_plotting` | `processed`. Verify the Cartesian impedance columns and derive phase from them. |
| `bdc_000419` ECM table and `bdc_000439` analysis time series | `processed`. The latter has Arbin measurement provenance and a publisher-defined table layout. |
| `bdc_000435` `2_charge_and_ride_A.csv` | `summary-or-field`. The authors logged BMS readings using an ESP32. Verify clock and channel mappings manually. |
| `bdc_000184` `cell_plsv2_*` CSVs | `processed`. The [paper][kit] documents this pulse-data export. Use the documented time origin in the manual profile. |

[pack]: https://zenodo.org/records/23372521/files/README.md?download=1
[pack-meta]: https://zenodo.org/records/23372521/files/metadata.zip?download=1
[kit]: https://doi.org/10.1038/s41597-024-03831-x

## Changes to BDS

- New automatic format support needs a verified tester export. A processed file
  can expose a general defect. Check the fix against eligible exports and keep
  that file in the manual workflow.
- A pull request description gives the source form of each evidence file.

## Input lists

Every input list that an automated run uses records the source form of each
file. This covers replay manifests, trial input lists and pipeline
configurations. Only `tester-export` entries run automatically.

### Reported cycle capacities

`bds.read_cycle_summary(path)` reads the Neware `Cycle` worksheet as one row per reported cycle,
including in a workbook that contains just that sheet. It preserves the source file, sheet,
one-based row, capacity column names and available clock bounds, and returns capacities in Ah.
This table is separate from sample-level `bds.read` output. Duplicate cycle IDs keep their
distinct worksheet rows.

For an author-prepared worksheet, pass `sheet`, `columns` (from `cycle_index`,
`charge_capacity_ah`, `discharge_capacity_ah`, `source_start`, `source_end` to worksheet
headers) and `capacity_unit="Ah"` or `"mAh"`. A mapped sheet needs the cycle ID and at
least one capacity column. It is recorded as author-reported.
