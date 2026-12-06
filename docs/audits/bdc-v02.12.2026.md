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

Under the maintainer's 6 December 2026 decision, automated replays must select
only inputs whose source form is
`tester-export` ([input scope](../input-scope.md)). The `artifact_role` column in
the CSV does not make that distinction. `publisher_measurement_candidate` also
covers processed and summary tables, for example `bdc_000416` (a re-saved table
with a pandas index) and `bdc_000060` (OCV and HPPC result tables). The inputs
need file-level source review before an automated replay selects them.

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

The CSV is the original paired comparison. An [independent replay of all
142 exact inputs](https://github.com/shiyunliu-battery/Battery-Data-Steward/pull/53#issuecomment-7431673239)
on `10d280f96fd31555f71291499e840311a0f96054` completed with a larger
per-file budget: 48 samples passed structural validation. `bdc_000226`
read 198,141 rows, with the temperature channel's role still under review.
`bdc_000401` returned 120,824 source rows and needed a declared mapping for
its elapsed-time and measured signals. These follow-up results apply to that
revision and those exact inputs.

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

## Verified reader behavior

The EC-Lab run reader landed in [#51](https://github.com/shiyunliu-battery/Battery-Data-Steward/pull/51).
[PR #55](https://github.com/shiyunliu-battery/Battery-Data-Steward/pull/55)
landed the BT-Lab and EA fixes below. The audit references the full publisher
files and their hashes.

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
| Maccor `bdc_000305` exercise, Warwick | The CSV itself says Maccor #3. The two audited revisions validate 6,313 rows and expose a flat `Cycle P` against `Cycle C` values 1–5. [PR #54](https://github.com/shiyunliu-battery/Battery-Data-Steward/pull/54) resolves the default for this header family: BDS chooses the varying cell counter, retains the raw columns with `keep_raw=True` and allows an explicit `Cycle P` override. [Publisher source](https://doi.org/10.5281/zenodo.4032561) |
| Chroma `bdc_000429` | The publisher's dictionary identifies three streams in Test12. A [source-row projection](https://github.com/shiyunliu-battery/Battery-Data-Steward/issues/52#issuecomment-7437760684) yields 31 valid Gamry EIS points, 2,345 Chroma records (60 with actual current missing) and 5,807 Morphee records. Each stream retains its source indices and its own clock. Alignment across instruments remains unverified. [Publisher source](https://doi.org/10.5281/zenodo.23263603) |
| Direct headerless and ambiguous imports | `bdc_000056` has an explicit publisher-backed mapping for the pilot spectra, shown below. `bdc_000058` lacks a measured elapsed-time column in the sampled CSV. A time-dependent calculation requires an independently supported sampling interval. |
| Native encoding gaps | `bdc_000078` has an explicit MF4-to-table path for two verified files. `bdc_000394` has an alternative import path for five native spectra. The original audit sample has zero measurements. Direct MF4 and affected MPR imports remain open. |
| Historical version coverage | The vendor inventory contains manuals where accessible and marks release lists or product pages separately. Restricted historical manuals, missing version labels and untested native exports remain outside the compatibility claim. A newer vendor manual does not establish compatibility with an older export. |

For a local replay, download the exact source URL and unpack the named member
where applicable. Check the input SHA-256 before comparing results. To use a
tested, explicit sheet or profile, pass that argument to the reader and record
it with the output. Native BioLogic MPRs require the optional `mpr` extra.

### Headerless pilot spectra in `bdc_000056`

The BDC record links the first dataset release. The replayed pilot files are
in the [publisher's v2 archive](https://doi.org/10.17632/dcbrc4zmc5.2).
The [data paper](https://doi.org/10.1016/j.dib.2026.112573), §3.1, identifies
the three positions as frequency, real impedance and imaginary impedance.
The author's `Factor_CurrentAmplitude/demo01_CurrentAmplitude.m` multiplies
both impedance columns by 1,000 when plotting in milliohms and retains the
sign of the third column. The source values are Hz, Ω and signed Im(Z) in Ω.

This explicit projection works for `MCLE3231_10mA.csv` (the CSV matrix's
exact input) and `MCLE3231_100mA.csv`. Both validate with all 54 measured
points and preserve the source row index through BDS's frequency sort.

```python
import bds
import polars as pl

raw = pl.read_csv(
    "MCLE3231_10mA.csv",
    has_header=False,
    new_columns=["Frequency (Hz)", "Re(Z)/Ohm", "Im(Z)/Ohm"],
).with_row_index("source_row_index")
raw.write_csv("mapped-pilot.csv")
spectrum = bds.read_eis("mapped-pilot.csv")
assert bds.validate_eis(spectrum).valid
```

Keep the original file, its SHA-256 and this mapping with derived files.

### Explicit workbook mapping in `bdc_000401`

The sampled `LFP_C_35_B_56_SOC_5-90_Part_2-2_ID_56号.xlsx` from the
[publisher archive](https://zenodo.org/records/21008092) has distinct
measured and setpoint columns. The `记录层-4` sheet validates with all
120,824 rows using `cycler="generic"`, `strict=False` and this
`read_with_report` profile. The first recorded interval is 10 ms.

```yaml
columns:
  record_index: 记录号
  date_time: 绝对时间
  voltage_v: 实际电压(V)
  current_a: 实际电流(A)
```

### Voltage and current channels in `bdc_000078`

In the [publisher's MDF 4.10 files](https://doi.org/10.5281/zenodo.13808866),
`Entropy-Test_Cell1.mf4` and `Fast-Charge_Test_Cell4.mf4` each contain one
`U` channel in V and one `I` channel in A. Each channel has a master time
in seconds. The two clocks match sample for sample within each file. The
[experimental report](https://doi.org/10.5281/zenodo.13772461) describes the
protocol and cell positions. Check the channel identities and clocks before
using the same extraction on another file.

With `asammdf` 8.8.35 installed, the following explicit extraction validated
1,150,617 entropy-test rows and 43,740 fast-charge rows in BDS. It preserves
the original numeric times, including values before the entropy recording's
start-time reference, and independently verifies their agreement.

```python
from asammdf import MDF
import bds
import numpy as np
import polars as pl

with MDF("Entropy-Test_Cell1.mf4") as mdf:
    assert len(mdf.whereis("I")) == len(mdf.whereis("U")) == 1
    current = mdf.get("I")
    voltage = mdf.get("U")

assert (voltage.unit, current.unit) == ("V", "A")
assert np.array_equal(current.timestamps, voltage.timestamps)
table = pl.DataFrame(
    {
        "Test Time (s)": voltage.timestamps,
        "Voltage (V)": voltage.samples,
        "Current (A)": current.samples,
    }
).with_row_index("Native Sample Index")
table.write_parquet("mf4-electrical.parquet")
data, report = bds.read_with_report(
    "mf4-electrical.parquet",
    cycler="generic",
    strict=False,
    keep_raw=True,
)
assert report.validation.valid
```

Record the original file hash, channel identities and MDF start time with
this derived electrical view. Capacity, power and thermal channels are
available separately in the original MDF. Other exports can contain
multiple signals with the same name or use different sampling clocks.

### BioLogic PEIS spectra in `bdc_000394`

The matrix sample's `VMP data` module declares zero recorded points. Galvani
0.5.0 reports an unsupported column ID before returning the record count.
Five other PEIS files from the same [publisher archive](https://doi.org/10.5281/zenodo.21805277)
have measurements and reproduce the backend error. The
[paper](https://doi.org/10.1039/D6EB00156D) identifies BioLogic hardware and
links to PyFlowBatt, which uses `yadg` for MPR extraction.

Using `yadg` 7.0.1 with `yadg.extractors.extract("eclab.mpr", path).to_dataset()`
on those five measured files, taking `freq` as Hz, `Re(Z)` as Ω and `-Im(Z)`
as negated imaginary impedance in Ω gives four 54-point spectra and one
33-point spectrum. BDS validated all 249 points after explicit projection to
`Frequency (Hz)`, `Re(Z)/Ohm` and `-Im(Z)/Ohm`, with a zero-based source
row index. Keep the original file and hash as evidence. The empty member
remains an empty acquisition.

BDS now reads the verified PEIS data-module version 11 directly. The native
header specifies a temperature field (206, Float32, °C) and a working-electrode
energy field (368, Float64, Wh) after the existing columns. BDS checks the
complete column order and exact record length before reading the data.

The publisher archive (`BatteryData.zip`, MD5
`20c1c90323bff6e457d106dc5f525f58`) contains 220 native PEIS files. The
updated reader opens the 194 previously unreadable measured files (9,357
points) and explicitly reports the six zero-record acquisitions. The other
20 spectra match the earlier output. All 10,011 measured points match the
authors' YADG extraction for frequency and signed complex impedance. The
temperature and energy values also match for all 9,357 points in the updated
layout. In 193 of these 194 measured files the native log identifies BT-Lab
1.81. One file has no log module. The exact source members and hashes used
for offline regression tests are in [the fixture notes](../../tests/fixtures/biologic/peis_v11/SOURCES.md).
