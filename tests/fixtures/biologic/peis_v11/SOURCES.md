# BioLogic PEIS binary fixtures

These are byte-for-byte members of `BatteryData.zip` from [Kimbell et al., *Dataset for publication “Revalidating KCrPDTA for aqueous redox flow batteries”*](https://doi.org/10.5281/zenodo.21805277), v2, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The copies use short local filenames.

| Fixture | Archive member | SHA-256 |
| --- | --- | --- |
| `peis-measured.mpr` | `StandardProtocol_RecycledKCrPDTA/StandardCell/empa__fcid000016/260223_lqir_1M-KCrPDTA-Recycled_PDTABuffpH8,8_630K_no-Bi_50Cycles_05_PEIS_CE1.mpr` | `bac954c5870bfbb5096b308b7665f1b5ce4f4a95b125a7cafe8b79fbd4960e86` |
| `peis-empty.mpr` | `StandardProtocol_RecycledKCrPDTA/StandardCell/empa__fcid000019/260303_lqir_1M-KCrPDTA-Recycled_PDTABufferpH8,8_630K_no-Bi_80percentSOC_Cell4_15kOhm_50Cycles_02_PEIS_CE4.mpr` | `08b772b9436ecd2f92aa4993721529a085e636046aaf67878e3adb99e038e3f0` |

`expected.csv` preserves the 54 measured rows, in order, from YADG 7.0.1 using the same `extract("eclab.mpr", path).to_dataset()` call as the [authors' PyFlowBatt reader](https://github.com/EmpaEconversion/PyFlowBatt/blob/49ea230d5c201ff8bf14737810993b2fc92cde70/pyflowbatt/read.py). It projects `freq` (Hz), `Re(Z)` and `-Im(Z)` (Ω), `Temperature` (°C), and `Energy we` (Wh). The second `.mpr` declares zero records in its native data module.
