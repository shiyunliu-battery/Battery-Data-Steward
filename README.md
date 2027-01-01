# Battery Data Steward

**Inspect. Validate. Trace. Reuse.**

[![Version 0.7.18](https://img.shields.io/badge/version-0.7.18-blue.svg)](CHANGELOG.md)
[![Python >=3.11](https://img.shields.io/badge/Python-%3E%3D3.11-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Battery Data Steward (BDS) reads raw battery tester exports and turns them into
reviewable time-series and EIS tables. It detects the format, explains how each
column, unit and current sign was mapped, flags time-axis and data-quality risks,
and writes a report of every decision it made.

BDS works on local files and never changes the source. It is independent and not
certified by any tester vendor; check representative exports from your own
software before automating (see [NOTICE.md](NOTICE.md)).

## Installation

```bash
python -m pip install battery-data-steward
```

Python 3.11 or newer. Optional extras add input formats: `yaml` (YAML profiles),
`matlab` (`.mat`), `mpr` (BioLogic `.mpr`) and `mdf` (ASAM MDF 4), for example
`pip install "battery-data-steward[mpr]"`. For development:
`python -m pip install -e ".[dev]"`.

## Quick start

```bash
bds inspect raw_export.csv                                   # check a file before converting it
bds convert raw_export.csv normalized.bds.csv --report auto  # convert and write review reports
bds convert raw_export.csv pybamm.csv --target pybamm        # export for a downstream tool
bds validate normalized.bds.csv
bds batch raw_exports normalized --recursive --manifest manifest.jsonl
bds audit raw_exports --recursive --html audit.html          # score a whole folder first
bds formats                                                  # adapters and their evidence tiers
```

```python
import bds

df = bds.read("raw_export.csv")  # Polars dataframe
df, report = bds.read_with_report("raw_export.csv", strict=False)
eis = bds.read_eis("impedance.csv")
```

## How it behaves

- **Current sign**: exports are charge-positive by default. The PyBaMM target
  is discharge-positive, and `current_sign="preserve"` keeps the source sign.
- **No silent repairs**: by default, time-axis problems and sampling gaps are
  reported, not fixed. Repairs need an explicit `repair_policy` or
  `time_sampling_policy`, and each repair is recorded.
- **Evidence**: every conversion carries provenance, warnings and validation
  results.
- **Profiles**: a JSON or YAML profile maps lab-specific headers when automatic
  mapping is not enough.

## Supported formats

Adapters cover NEWARE, Arbin, Maccor, BioLogic, Gamry, Repower, PEC, Novonix,
BaSyTec, Keysight Scienlab, Digatron, LANDT, Nebula, ZKETECH, Bitrode, Chroma,
Solartron, Elektro-Automatik, Metrohm Autolab, Zahner and Hioki exports.
Generic readers handle CSV, Excel, MATLAB and Parquet tables with
recognisable time, voltage and current columns.

Zahner spectra are read from the Thales `.ism` binary as well as from its ASCII lists,
and Chroma 17020 Detail reports are read beside Battery Pro exports.

BDS 0.7.17 preserves Chroma loop counters, step labels and step end reasons.
See [step and cycle semantics](docs/step-cycle-semantics.md).

BDS 0.7.16 reads Autolab NOVA sweeps and charge or rest records, Zahner Thales
impedance lists and Hioki BT4560 logs with the supported column layout. It
recognises Gamry and Digatron EIS exports and uses the recorded real and
imaginary impedance in Arbin ACIM tables.

With the `mdf` extra, Keysight Energy Storage Discover `.mf4` files need no
profile for voltage, current and available chamber temperature. The `mpr` extra
adds support for BioLogic GEIS monitoring rows, step time, temperature and
working-electrode energy.

See [supported formats](docs/supported-formats.md) for what each adapter reads.

## Scope

A successful conversion shows that the table is well formed and traceable. It
does not show that the data can support a given analysis or conclusion. Feature
extraction belongs to Battery Feature Lab and evidence packages to Battery
Context.

## Documentation

- [Python API reference](docs/api-reference.md)
- [Supported formats](docs/supported-formats.md)
- [Current sign convention](docs/current-sign.md)
- [Step and cycle semantics](docs/step-cycle-semantics.md)
- [Diagnostics and audit reports](docs/diagnostics.md)
- [Warning and issue codes](docs/warning-codes.md)
- [All documentation](docs/index.md), including migration from 0.6.x

## License

MIT. See [LICENSE](LICENSE) and [NOTICE.md](NOTICE.md).
