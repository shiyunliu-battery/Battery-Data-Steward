"""Zahner Thales spectra: the binary .ism, the ASCII list saved with it, and the text export of its values."""

import math
from pathlib import Path

import pytest

import bds

ISM = Path(__file__).parent / "fixtures" / "zahner" / "thales-spectrum.ism"
# The CSV list Autolist writes for Excel, shortened from bdc_000426 with made-up values. Lines end with a bare CR.
THALES_CSV = (
    "sep=,\rFile.......:  cell_a - MAR;26.2024\r\rSystem.....:  \rPotential..:  4.1020V; Ampl: 5mV\r"
    "Current....:  73.134mA\rTemperature:  18.4+-0.5C\rTime.......:  13:03:15 - 13:22:10\rComment....:  \r"
    "(area/cm^2):  \r\rImpedance samples\r\rLines:   3\rColumns: 7\r\r"
    "Number,Frequency/Hz,impedance_R/Ohm,impedance_I/Ohm,Significance,Time/s,Voltage/V,Current/A\r"
    "1,1.0000e+04,4.1100e-02,5.2540e-02,1.000,0.0,4.1019,2.732e-01\r"
    "2,1.0000e+02,4.0312e-02,3.5007e-03,0.999,2.0,4.1019,2.682e-01\r"
    "3,1.0000e+00,6.0292e-02,-2.2555e-02,0.999,3.5,4.1019,2.641e-01\r"
)


def _thales_list(frame, *, scale=1.0):
    rows = [
        f"{n:4d} {f:.4e} {math.hypot(re, im) * scale:.4e} {math.degrees(math.atan2(im, re)):.2f} 1.000 0.0"
        for n, (f, re, im) in enumerate(
            frame.select("Frequency_Hz", "Zre_exp_Ohm", "Zim_exp_Ohm").iter_rows(), 1
        )
    ]
    return "\n".join(
        [
            "File.......:  spectrum - OCT,23.2024",
            "Potential..:  -4.0675V",
            "Current....:  974.98mA",
            f"Lines:   {len(rows)}",
            "Columns: 5",
            "",
            "Number   Frequency/Hz    impedance/Ohm       Phase/deg    Significance       Time/s",
            *rows,
            "",
        ]
    )


def test_binary_spectrum_gives_every_stored_digit():
    assert (bds.detect(ISM).cycler, bds.detect_kind(ISM).kind) == ("zahner", "eis")

    spectrum = bds.read_eis(ISM)

    # values of Zahner's own reader (zahner_analysis 26.42.0)
    assert spectrum.height == 21
    first, last = spectrum.row(0, named=True), spectrum.row(-1, named=True)
    assert (first["Frequency_Hz"], last["Frequency_Hz"]) == (10000.0, 0.1)
    assert first["Zre_exp_Ohm"] == pytest.approx(0.01320482329964555, rel=1e-12)
    assert first["Zim_exp_Ohm"] == pytest.approx(0.0112767412302907, rel=1e-12)
    assert last["Zim_exp_Ohm"] == pytest.approx(-0.0025325066284916475, rel=1e-12)
    assert last["Time/s"] == pytest.approx(133.2665)
    # the cell was connected the other way round; the stored sign is kept
    assert last["Voltage/V"] == pytest.approx(-4.0675764557240175)
    assert last["Current/A"] == pytest.approx(0.9749746313372543)


def test_binary_spectrum_without_operating_point_still_gives_the_impedance(tmp_path):
    path = tmp_path / "old.ism"
    path.write_bytes(ISM.read_bytes()[: 12 + 21 * 34])  # only the arrays, as when the metadata cannot be read

    spectrum = bds.read_eis(path)

    assert spectrum.height == 21 and "Voltage/V" not in spectrum.columns


@pytest.mark.parametrize("damage", ["cut", "version", "frequency"])
def test_unreadable_binary_names_the_ascii_alternative(tmp_path, damage):
    content = bytearray(ISM.read_bytes())
    if damage == "cut":
        del content[200:]
    elif damage == "version":
        content[5] = 0xFD
    else:
        content[12:20] = bytes(8)  # a frequency of 0 Hz
    path = tmp_path / "spectrum.ism"
    path.write_bytes(content)

    if damage != "frequency":
        assert bds.detect_kind(path).kind == "unsupported"
        assert bds.detect(path).cycler != "zahner"
    with pytest.raises(bds.BatteryDataStewardError, match="read the ASCII list"):
        bds.read_eis(path)


def test_csv_list_with_an_excel_separator_line(tmp_path):
    path = tmp_path / "cell_a.csv"
    path.write_bytes(THALES_CSV.encode("latin-1"))

    assert (bds.detect(path).cycler, bds.detect_kind(path).kind) == ("zahner", "eis")
    spectrum = bds.read_eis(path)
    assert spectrum["Frequency_Hz"].to_list() == [10000.0, 100.0, 1.0]
    assert spectrum["Zim_exp_Ohm"].to_list() == [0.05254, 0.0035007, -0.022555]


@pytest.mark.parametrize("gap", ["\t", "\t\t"])
def test_text_with_primed_impedance_headers(tmp_path, gap):
    # Header of two re-exported spectra in bdc_000426; one of them aligns its columns with extra tabs.
    path = tmp_path / "export.txt"
    path.write_text(
        "frequency (Hz)\timpedance (Ω)\tphase / rad (rad)\tphase / deg (°)\timpedance' (Ω)\timpedance'' (Ω)\t"
        "time (s)\tsignificance\n"
        f"10000{gap}0.05\t0.927295{gap}53.1301\t0.03\t0.04\t0{gap}1\n"
        f"1000{gap}0.05\t0.643501{gap}36.8699\t0.04\t0.03\t1.5{gap}1\n"
        f"1{gap}0.05\t-0.643501{gap}-36.8699\t0.04\t-0.03\t3{gap}0.999\n",
        encoding="utf-8",
    )

    assert bds.detect_kind(path).kind == "eis"
    spectrum = bds.read_eis(path)
    assert spectrum["Zre_exp_Ohm"].to_list() == [0.03, 0.04, 0.04]
    assert spectrum["Zim_exp_Ohm"].to_list() == [0.04, 0.03, -0.03]
    source = next(i for i in bds.convert_eis(path, tmp_path / "out.csv").issues if i.code == "eis-source")
    assert source.details["impedance_unit_source"] == "header"


def test_batch_reads_a_spectrum_once_when_its_list_lies_beside_it(tmp_path):
    source = tmp_path / "in"
    source.mkdir()
    (source / "a.ism").write_bytes(ISM.read_bytes())
    (source / "a.txt").write_text(_thales_list(bds.read_eis(ISM)), encoding="latin-1")
    # the list of another spectrum under the same name, as for cell6_wk24_soc100 in bdc_000426
    (source / "b.ism").write_bytes(ISM.read_bytes())
    (source / "b.txt").write_text(_thales_list(bds.read_eis(ISM), scale=1.2), encoding="latin-1")

    records = {
        Path(r["input_path"]).name: r for r in bds.batch_convert(source, tmp_path / "out", format="csv")
    }

    assert records["a.ism"]["record_type"] == "skipped"
    assert records["a.ism"]["skip_reason"] == "the same spectrum is read from a.txt"
    written = {name: Path(r["output_path"]).name for name, r in records.items() if r["output_path"]}
    assert written == {"a.txt": "a.eis.csv", "b.ism": "b.ism.eis.csv", "b.txt": "b.eis.csv"}
