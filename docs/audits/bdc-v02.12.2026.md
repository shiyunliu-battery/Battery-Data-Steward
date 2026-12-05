# Cross-tester replay against Battery Data Commons v02.12.2026

## Scope

The input catalogue is the
[BDC registry release v02.12.2026](https://batterydatacommons.org/releases/datasets.jsonl)
with SHA-256 `ddd88608f38c801d016bd2d1bfa69f07aaf4405a8a8a07f56130676f145dc62e`.
The catalogue contains 397 active records. The replay used one publisher file
per selected BDC ID and multiple original files where a linked-run assertion
required them. Identical input bytes were sent through BDS main
`2aec0ddc40fff64c14f043ee3ade52d06c13aef5` and PR #51
`94e136f704853cea25c4d67b6fd99fe2201b4403`. The [CSV evidence](bdc-v02.12.2026.csv)
records the download URL, archive member and SHA-256 of each replay input.
The [vendor document inventory](bdc-v02.12.2026-vendor-documents.md) records
versions and formats the public literature actually identifies.

Clearly unrelated helper and synthetic files were excluded from the replay.
The remaining sampling includes native files, publisher-standardised
measurements, measured derived curves and auxiliary measurements. Publication
selection alone cannot establish a native format or software version. Missing
version metadata and sources without an eligible downloaded sample remain open.

## Paired results

- **142 distinct BDC IDs** are represented after excluding a sampled dataset
  member explicitly marked synthetic. The input hashes are distinct.
- **139** produced the same result class, row count and table fingerprint
  where those values exist on both main and PR #51. **Three** remained outside
  the individual read budget on both revisions after rerunning with a
  100-second budget. No conversion difference was reproduced in the paired
  completed cases.
- **47 of 142** samples passed structural validation on both revisions,
  including the one declared Maccor locale profile. **92** completed without
  a validated table. **27** had at least one direct source-value check,
  using an explicitly unit-labelled source column and the reported mapping.
- **65 of 142** had a named instrument in BDC metadata. This count covers
  labelled files, not distinct certified makes or software versions. Some
  files identify the instrument independently, as the Maccor export below does.
- The follow-up retained the paired results and changed EA data-kind routing
  while preserving the complete normalised table fingerprint. It also
  finished the `bdc_000309` input with 3,594,269 rows. The initial results
  were time-limited, so both previous revisions were repeated in isolation
  with a 145-second budget. Their resulting table fingerprints match.

A time series is read with `read_with_report(strict=False)` and still has to
pass `report.validation.valid`. This preserves diagnostics for unusable
clocks or missing measurements. EIS inputs use `read_eis` and `validate_eis`.
The Maccor case `bdc_000154` uses the previously verified dot-decimal profile.
Converted columns, row counts and deterministic table fingerprints are
compared across versions. Direct raw-value checks are recorded separately
for columns with explicit units and available provenance. A valid table
does not establish that a cycle counter, experimental phase or application
is correct. Summaries, single-channel traces, and instrument logs often
require different downstream workflows.

## Real-file changes in this follow-up

- **BT-Lab BCS-810, `bdc_000335`.** The publisher's BT-LAB settings and
  two full `.mpr` files share the acquisition timestamp and numbered
  `CA1` filename channel. With this patch, one run has bank A, channel 1,
  a 324-point GEIS file and a 2,238,401-row GCPL file. The settings
  also contain two Loop controls. The reader groups the files and keeps the
  techniques and spectra separate. The native GCPL table lacks a measured
  current column, so it is not treated as a complete three-signal time series.
  The included GEIS fixture (first 5 of 324 points) and reduced settings are excerpts from Binbin Zhu and
  Daniel Schröder, 2026, [Zenodo](https://doi.org/10.5281/zenodo.18925051),
  CC BY 4.0.
- **EA-PSB 10000 4U, `bdc_000397`.** Bulk routing previously returned
  an unknown kind for the electrical log even though explicit reading worked.
  Detection now applies the same inline-unit rule already used by
  normalisation. It recognises actual-value columns only when recorded values
  supply volts and amperes. The whole source has 1,713 records.
  The relative time, voltage and current values are reproduced by the
  existing read path. A physical battery sign convention still needs test
  evidence when the file only supplies power-supply status.
  [Publisher source](https://zenodo.org/records/22273467).
- **Neware BTS-4008, `bdc_000262`.** Both versions read the original Detail
  workbook with 33,381 rows. The voltage and current values match their
  explicitly labelled source columns. The source reports time ties.
  [Publisher source](https://doi.org/10.17632/v36y3kd8zg.1).

## Review before claiming broader coverage

The open maintainer decisions are tracked in [BDS issue #52](https://github.com/shiyunliu-battery/Battery-Data-Steward/issues/52).

| Case | Evidence and unresolved decision |
| --- | --- |
| Maccor `bdc_000305` exercise, Warwick | The CSV itself says Maccor #3 although the BDC maker field is Unknown. Both revisions validate 6,313 rows and expose a flat `Cycle P` against `Cycle C` values 1–5. Current magnitudes agree row by row; the `Md` column accounts for the expected sign changes on discharge. Declaring `columns.cycle_index: Cycle C` produces 1–5. Confirm which counter the downstream capacity calculation should use before applying this choice automatically to other Maccor exports. [Publisher source](https://doi.org/10.5281/zenodo.4032561) |
| Chroma `bdc_000429` | The publisher table combines electrical records and spectra. Choose the measured stream and the provenance for the shared time axis. The standard EIS reader reports the invalid cells. [Publisher source](https://zenodo.org/records/23263603) |
| Direct headerless and ambiguous imports | For example, the Gamry-published table in `bdc_000056` needs a confirmed column map. `bdc_000058` lacks a measured elapsed-time column in the selected CSV. Physical quantities and an instrument sampling rate cannot be established solely from the dataset ID. |
| Native encoding gaps | The MF4 file in `bdc_000078` still needs a reader and channel mapping; the binary BioLogic sample `bdc_000394` uses column ID 206, which the installed Galvani backend could not decode. Confirm native channel definitions before assigning units. |
| Historical version coverage | The vendor inventory contains manuals where accessible and marks release lists or product pages separately. Restricted historical manuals, missing version labels and untested native exports remain outside the compatibility claim. A newer vendor manual does not establish compatibility with an older export. |

For a local replay, download the exact source URL and unpack the named member
where applicable. Check the input SHA-256 before comparing results. To use a
tested, explicit sheet or profile, pass that argument to the reader and record
it with the output. Native BioLogic MPRs require the optional `mpr` extra.
