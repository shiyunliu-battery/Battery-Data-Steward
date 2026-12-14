Both fixtures are excerpts of Digatron CSV exports in Sadia Tasnim Mowri, Anup Barai,
Muhammad Sheikh, Sangamitra Moharana and James Marco, *LG M50 first- and second-life
degradation-mode dataset*, [Mendeley Data rvhjw633df v1](https://doi.org/10.17632/rvhjw633df.1),
CC BY 4.0 (Battery Data Commons `bdc_000198`). Lines are copied unchanged and in order; the
repository stores them with LF line endings (the source files use CRLF).

`publisher-rpt-excerpt.csv` holds lines 1–25, 28497–28512 and 28650–28657 of
`1st life RPT_Final/cell 1, 2, 3, 4/Cell001_RPT_0p5C_0p3C_100_0_120cyc_25degC.csv`
(SHA-256 `c3b526cb537dea155b784b04b8d275725af15c82eedca69d65dcea01a2a6c43c`): the information
block, column and units rows, the programme start, the start of a discharge pulse with values in
two columns that have no name, and a row whose only value is in such a column.

`publisher-cycling-excerpt.csv` holds lines 1–15, 884–900 and 3960–3976 of
`1st life cycling_Final/cell 12, 13/cyc 121 to 140/cell12_cyc 121 to 140_0.7C_1C.csv`
(SHA-256 `102c600734d4d49d90eb15235483bd1ac979a7230f89fbaaf2301a8cfb66ec2e`): the start of a
charge step and of a discharge step, the latter with values in the unnamed column between
`WhAccu` and `Watt`.

`eis-export.csv` is a complete Digatron EIS export in Phillip Kollmeyer, *Panasonic 18650PF Li-ion Battery Data*,
[Mendeley Data 10.17632/wykht8y7tg.1](https://doi.org/10.17632/wykht8y7tg.1), CC BY 4.0 (Battery Data Commons
`bdc_000016`): `Panasonic 18650PF Data/25degC/EIS/3541_EIS00001.csv` (SHA-256
`419c8cdc9f23730d93d998614632c2449872609dc6a074117c8c1dee94448b47`), copied unchanged except for LF line
endings (the source file uses CRLF). Its units row gives
`[EIS]` for the impedance and frequency columns instead of a unit.
