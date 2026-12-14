Two Maccor procedure files (XML, `<MaccorTestProcedure>`) copied unchanged from Toyota Research Institute's
[beep](https://github.com/TRI-AMDD/beep) repository at commit `f2b984e4bbf54554d9514c1defc81d09ac2a3dee`, under the
Apache License 2.0 (a copy is in `LICENSE-beep.txt`):

| File | Source path | SHA-256 |
|---|---|---|
| `EXP.000` | `beep/protocol/procedure_templates/EXP.000` | `7b7226aef2a07dbb8963467451b46855928448236214376150fc60e669b26156` |
| `goto_end_example.000` | `tests/test_files/goto_end_example.000` | `ad2c4ec809181c97b5690c126e79f171b8432f54a68253b5b23631a7f5c46174` |

`EXP.000` has nested Do/Loop blocks, C-rate set points, a voltage limit on a constant-current charge, charge
functions and protection end conditions; `goto_end_example.000` is a three-step procedure that ends by going to
its last step. They are programmes only: no measurements.
