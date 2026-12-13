Both fixtures are reduced copies of Nebula BTS workbooks in Juqiang Feng, *Dataset of
multi-dimensional electrical performance for large-capacity mining power lithium-ion batteries at
early calendar aging under coupled temperature and SOC conditions*,
[Mendeley Data 10.17632/dhr726bk6z.2](https://doi.org/10.17632/dhr726bk6z.2), CC BY 4.0 (Battery
Data Commons `bdc_000409`). Each keeps all six sheets of its source with their names, column rows and
cell values; only rows are left out, so the step layer and the record layer still agree. The
workbooks were rewritten with openpyxl, so cell formatting is not kept.

`bts-hppc-pulse-excerpt.xlsx` comes from the export with Chinese sheet and column names: the HPPC
file of cell `00GCB7D2323002E610008012` (50 % SOC, 60 °C) before storage, in the archive named after
that cell (SHA-256 `04f707ff63ff15b8f1aae4396e6744ebe50ab5609ed84e19a43dfe0b23aa73b5`). It keeps
the test information and programme sheets whole, the cycle layer's column row and the row of cycle 3, the
first nine rows of the log, and the step-layer and record-layer rows of steps 13–16 (a discharge
pulse, a rest, a charge pulse and a rest).

`bts-english-cv-excerpt.xlsx` comes from the export with English sheet and column names:
`Dataset of multi-dimensional electrical performance for large-capacity mining power lithium-ion batteries at early calendar aging V2.zip/B1-L162318B0008_SOC30_45C/0D/SOC-adjustment/L162318B0008_L20357_1.xlsx`
(SHA-256 `fad3eb21dbf2d00b249cf1b2fad5d59e8ba076876b96c0b9dc7bf24761a80ba9`). It keeps the test
information and programme sheets whole, the cycle layer's column row and first cycle, the first seven rows of the
log, and the step-layer and record-layer rows of step 3 (a constant-voltage charge).
