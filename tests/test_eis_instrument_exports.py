"""Impedance files recognised by the instrument that wrote them. Layouts shortened from Battery Data Commons."""

import sys
import types

import pandas as pd
import polars as pl

import bds

ZAHNER = (
    "File.......:  f0010_bol_nfra - MAY,28.2024\n\nSystem.....:\nPotential..:  3.6580V\n"
    "Current....:  -238.59uA, Ampl: 186mA\nTemperature:  49.2+-0.0C\n\nImpedance samples\n\n"
    "Lines:   3\nColumns: 7\n\n"
    "Number   Frequency/Hz   impedance_R/Ohm   impedance_I/Ohm   Significance   Time/s    Voltage/V   Current/A \n"
    "   1      1.0000e+03       2.9391e-01       -4.7776e-02        1.000           0.0     3.6828    -2.382e-04\n"
    "   2      1.5849e+03       2.8020e-01       -4.2517e-02        1.000           1.8     3.6826    -2.382e-04\n"
    "   3      2.5119e+03       2.6799e-01       -3.6986e-02        1.000           2.8     3.6829    -2.382e-04\n"
)


def _note(report, code):
    return next(issue for issue in report.issues if issue.code == code)


def test_autolab_sweep_keeps_its_repeats_and_the_stored_sign(tmp_path):  # bdc_000441
    path = tmp_path / "sweep.xlsx"
    header = [
        "Index", "Repeat", "Frequency (Hz)", "Time (s)",
        "WE.Z' (Ω)", 'WE.-Z" (Ω)', "WE.|Z| (Ω)", "WE.-Phase (°)",
    ]  # fmt: skip
    rows = [
        [1, 1, 1000.0, 0.0, 0.050, -0.010, 0.0510, -11.31],
        [2, 1, 1.0, 1.0, 0.060, 0.004, 0.0601, 3.81],
        [3, 2, 1000.0, 2.0, 0.051, -0.011, 0.0522, -12.17],
        [4, 2, 1.0, 3.0, 0.061, 0.005, 0.0612, 4.69],
    ]
    pd.DataFrame(rows, columns=header).to_excel(path, index=False)

    assert (bds.detect(path).cycler, bds.detect_kind(path).kind) == ("autolab", "eis")
    first = bds.read_eis(path).filter(pl.col("Repeat") == 1).sort("Index")
    assert first["Zre_exp_Ohm"].to_list() == [0.050, 0.060]
    assert first["Zim_exp_Ohm"].to_list() == [0.010, -0.004]
    source = _note(bds.convert_eis(path, tmp_path / "out.csv"), "eis-source").details
    assert source["imaginary_stored_as"] == "-Im(Z)"
    assert (source["impedance_unit"], source["impedance_unit_source"]) == ("Ohm", "header")


def test_autolab_rest_reads_the_measured_current_not_the_last_set_point(tmp_path):  # bdc_000441
    path = tmp_path / "rest.xlsx"
    pd.DataFrame(
        [[1, 7127.2, 0.2, 3.5745, -0.0075, 1427.97], [2, 7128.2, 0.2, 3.5744, -0.0074, 1427.96]],
        columns=[
            "Index", "Time (s)", "Current applied (A)", "WE.Potential (V)", "WE.Current (A)", "WE.Charge (C)",
        ],
    ).to_excel(path, index=False)  # fmt: skip

    frame, report = bds.read_with_report(path)

    assert report.cycler == "autolab"
    assert frame["current_a"].to_list() == [-0.0075, -0.0074]
    assert frame["voltage_v"].to_list() == [3.5745, 3.5744]


def test_zahner_spectrum_ends_before_its_harmonic_records(tmp_path):  # bdc_000080
    path = tmp_path / "nfra.txt"
    path.write_text(
        ZAHNER + "\nTHD-data:\ndata: normalized    frq: 1.0e+3   harm:  7.9e-5   1.97e-4  noise: 1.34e-3\n",
        encoding="utf-8",
    )

    assert (bds.detect(path).cycler, bds.detect_kind(path).kind) == ("zahner", "eis")
    assert bds.read_eis(path)["Number"].sort().to_list() == [1, 2, 3]
    report = bds.convert_eis(path, tmp_path / "out.csv")
    assert _note(report, "eis-thd-section").details == {"source_lines": [18, 19]}


def test_gamry_spectrum_is_recognised_by_its_experiment_tag(tmp_path):  # bdc_000402
    path = tmp_path / "PWREISGALV.DTA"
    path.write_text(
        "EXPLAIN\nTAG\tPWR800_GALVEIS\nPSTAT\tPSTAT\tREF3000-25140\tPotentiostat\nZCURVE\tTABLE\n"
        "\tPt\tTime\tFreq\tZreal\tZimag\n\t#\ts\tHz\tohm\tohm\n"
        "\t0\t1\t5000\t0.0150\t0.0041\n\t1\t2\t1000\t0.0139\t-0.0012\n",
        encoding="utf-8",
    )

    detection = bds.detect(path)
    assert (detection.cycler, detection.confidence) == ("gamry", 0.98)
    assert bds.detect_kind(path).kind == "eis"
    assert bds.read_eis(path).sort("Pt")["Zim_exp_Ohm"].to_list() == [0.0041, -0.0012]


def test_digatron_spectrum_is_recognised_by_its_columns():  # bdc_000016
    from pathlib import Path

    path = Path(__file__).parent / "fixtures" / "digatron" / "eis-export.csv"
    assert bds.detect(path).cycler == "digatron"


def test_arbin_acim_reads_the_recorded_parts(tmp_path):  # bdc_000250
    path = tmp_path / "cell_ACIM.CSV"
    path.write_text(
        "Frequency,Zmod,Zphz,Zreal,Zimg\n0.1001,0.0228,-7.9291,0.0226,-0.0032\n7431.402,0.0159,23.4,0.0146,0.0063\n",
        encoding="utf-8",
    )
    frame = bds.read_eis(path).sort("Frequency_Hz")
    assert frame["Zre_exp_Ohm"].to_list() == [0.0226, 0.0146]
    assert frame["Zim_exp_Ohm"].to_list() == [-0.0032, 0.0063]


def test_mpr_monitoring_rows_are_separated_from_the_spectrum(tmp_path, monkeypatch):  # bdc_000007
    names = [
        "freq/Hz", "Re(Z)/Ohm", "-Im(Z)/Ohm", "|Z|/Ohm", "Phase(Z)/deg", "time/s", "<Ewe>/V", "<I>/mA",
    ]  # fmt: skip
    table = pd.DataFrame(
        [[0, 0, 0, 0, 0, 1.0, 4.1, -0.1], [1000, 0.076, -0.025, 0.080, 18.2, 2.0, 4.1, -0.2]], columns=names
    )
    reader = types.SimpleNamespace(MPRfile=lambda _path: types.SimpleNamespace(data=table))
    monkeypatch.setitem(sys.modules, "galvani", types.SimpleNamespace(BioLogic=reader))
    path = tmp_path / "GEIS.mpr"
    path.write_bytes(b"BIO-LOGIC MODULAR FILE\x1a")

    report = bds.convert_eis(path, tmp_path / "out.csv")

    assert _note(report, "eis-ec-lab-monitoring").details["monitoring_rows"] == 1
    assert pl.read_csv(tmp_path / "out.csv")["Zim_exp_Ohm"].to_list() == [0.025]


def test_an_mpr_layout_galvani_does_not_know_is_reported(tmp_path, monkeypatch):  # bdc_000394
    def refuse(_path):
        raise NotImplementedError("Column ID 206 after column Ns is unknown")

    reader = types.SimpleNamespace(MPRfile=refuse)
    monkeypatch.setitem(sys.modules, "galvani", types.SimpleNamespace(BioLogic=reader))
    monkeypatch.setattr("battery_data_steward.io._read_biologic_peis_v11", lambda *_: None)
    path = tmp_path / "cycling.mpr"
    path.write_bytes(b"BIO-LOGIC MODULAR FILE\x1a")

    kind = bds.detect_kind(path)
    assert kind.kind == "unknown"
    assert "Column ID 206" in kind.reason
