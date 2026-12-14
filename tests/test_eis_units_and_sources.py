"""Declared EIS units, the electrode area, and the record of how each EIS file was read."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import battery_data_steward as bds
from battery_data_steward.exceptions import ConversionError


def _write(path, text):
    path.write_text(text, encoding="utf-8")
    return path


def _issues(report, code):
    return [issue for issue in report.issues if issue.code == code]


def _source(report):
    (issue,) = _issues(report, "eis-source")
    assert issue.level == "info"
    return issue.details


def test_declared_kilohertz_scales_a_generic_frequency_column(tmp_path):
    hz = _write(tmp_path / "hz.csv", "Frequency,Zre,Zim\n1000,0.1,-0.01\n1,0.4,-0.05\n")
    khz = _write(tmp_path / "khz.csv", "Frequency,Zre,Zim\n1,0.1,-0.01\n0.001,0.4,-0.05\n")

    in_hz = bds.read_eis(hz)
    in_khz = bds.read_eis(khz, frequency_unit="kHz")

    assert in_khz["Frequency_Hz"].to_list() == pytest.approx(in_hz["Frequency_Hz"].to_list())
    assert in_khz["Zre_exp_Ohm"].to_list() == in_hz["Zre_exp_Ohm"].to_list()

    report = bds.convert_eis(khz, tmp_path / "out.csv", frequency_unit="kHz")
    source = _source(report)
    assert source["frequency_unit"] == "kHz"
    assert source["frequency_unit_source"] == "declared"
    assert source["frequency_factor_to_hz"] == 1000.0
    assert "multiplied by 1000" in _issues(report, "eis-source")[0].message


def test_undeclared_generic_units_are_recorded_as_assumed(tmp_path):
    path = _write(tmp_path / "plain.csv", "Frequency,Zre,Zim\n10,0.1,-0.01\n1,0.2,-0.02\n")

    source = _source(bds.convert_eis(path, tmp_path / "out.csv"))

    assert source["frequency_unit"] == "Hz"
    assert source["frequency_unit_source"] == "assumed"
    assert source["impedance_unit"] == "Ohm"
    assert source["impedance_unit_source"] == "assumed"


def test_electric_impedance_headers_use_measured_signed_components(tmp_path):
    path = _write(
        tmp_path / "spectrum.csv",
        "Frequency,ModulusOfImpedance,PhaseAngle,RealElectricImpedance,maginaryElectricImpedance\n"
        "0.005,0.02885,-0.2477,0.02797,-0.00707\n"
        "1000,0.01000,0.2915,0.00960,0.00288\n",
    )

    kind = bds.detect_kind(path)
    assert kind.kind == "eis"
    assert kind.evidence["columns"][-2:] == ["RealElectricImpedance", "maginaryElectricImpedance"]
    frame = bds.read_eis(path).sort("Frequency_Hz")
    assert frame["Zre_exp_Ohm"].to_list() == [0.02797, 0.00960]
    assert frame["Zim_exp_Ohm"].to_list() == [-0.00707, 0.00288]

    source = _source(bds.convert_eis(path, tmp_path / "out.csv"))
    assert source["form"] == "cartesian"
    assert source["columns"]["imaginary"] == "maginaryElectricImpedance"
    assert source["impedance_unit_source"] == "assumed"


def test_zahner_polar_text_retains_the_source_smoothing_label(tmp_path):
    path = _write(
        tmp_path / "spectrum.txt",
        "File.......: spectrum\rCurrent....: 976mA, Ampl: 50mA\r"
        "Smooth samples:\r\rLines: 2\rColumns: 3\r\r"
        "Number   Frequency/Hz   Impedance/Ohm   Phase/deg\r"
        " 1        0.1            0.017           -60\r"
        " 2        1.0            0.012            30\r",
    )

    kind = bds.detect_kind(path)
    assert kind.kind == "eis"
    assert kind.evidence["columns"] == ["Number", "Frequency/Hz", "Impedance/Ohm", "Phase/deg"]
    frame = bds.read_eis(path).sort("Frequency_Hz")
    assert frame["Number"].to_list() == [1, 2]
    assert frame["Phase_exp_deg"].to_list() == pytest.approx([-60.0, 30.0])
    assert frame["Zre_exp_Ohm"].to_list() == pytest.approx([0.0085, 0.01039230485])
    assert frame["Zim_exp_Ohm"].to_list() == pytest.approx([-0.01472243186, 0.006])
    report = bds.convert_eis(path, tmp_path / "out.csv")
    assert _source(report)["impedance_unit_source"] == "header"
    assert _source(report)["phase_unit_source"] == "header"
    assert _issues(report, "eis-source-processing")[0].details == {"source_label": "Smooth samples"}


def test_a_declaration_that_contradicts_the_header_is_refused(tmp_path):
    path = _write(tmp_path / "labelled.csv", "Frequency (Hz),Re(Z)/Ohm,Im(Z)/Ohm\n10,0.1,-0.01\n")

    with pytest.raises(ConversionError, match="labelled in Hz"):
        bds.read_eis(path, frequency_unit="kHz")
    with pytest.raises(ConversionError, match="labelled in ohm"):
        bds.read_eis(path, impedance_unit="mOhm")
    # agreeing declarations are accepted and the header is named as the source
    source = _source(bds.convert_eis(path, tmp_path / "out.csv", frequency_unit="Hz", impedance_unit="Ohm"))
    assert source["frequency_unit_source"] == "header"
    assert source["impedance_unit_source"] == "header"


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"frequency_unit": "khz"}, "frequency_unit must be one of"),
        ({"impedance_unit": "ohm/cm"}, "impedance_unit must be one of"),
        ({"impedance_unit": "Ohm*cm2"}, "positive electrode_area_cm2"),
        ({"impedance_unit": "Ohm*cm2", "electrode_area_cm2": 0.0}, "positive electrode_area_cm2"),
        ({"electrode_area_cm2": 2.0}, "only with an area-specific"),
        ({"impedance_unit": "Ohm", "electrode_area_cm2": 2.0}, "only with an area-specific"),
    ],
)
def test_invalid_unit_declarations_are_refused(tmp_path, kwargs, message):
    path = _write(tmp_path / "plain.csv", "Frequency,Zre,Zim\n10,0.1,-0.01\n")

    with pytest.raises(ConversionError, match=message):
        bds.read_eis(path, **kwargs)


def test_milliohm_and_area_specific_impedance_are_given_in_ohm(tmp_path):
    absolute = _write(tmp_path / "abs.csv", "Frequency,Zre,Zim\n10,0.1,-0.01\n")
    milliohm = _write(tmp_path / "mohm.csv", "Frequency,Zre,Zim\n10,100,-10\n")
    specific = _write(tmp_path / "asi.csv", "Frequency,Zre,Zim\n10,0.2,-0.02\n")

    reference = bds.read_eis(absolute)
    for path, kwargs in (
        (milliohm, {"impedance_unit": "mOhm"}),
        (specific, {"impedance_unit": "Ohm cm²", "electrode_area_cm2": 2.0}),
    ):
        frame = bds.read_eis(path, **kwargs)
        assert frame["Zre_exp_Ohm"].to_list() == pytest.approx(reference["Zre_exp_Ohm"].to_list())
        assert frame["Zim_exp_Ohm"].to_list() == pytest.approx(reference["Zim_exp_Ohm"].to_list())

    source = _source(
        bds.convert_eis(specific, tmp_path / "out.csv", impedance_unit="Ohm*cm2", electrode_area_cm2=2.0)
    )
    assert source["impedance_unit"] == "Ohm*cm2"
    assert source["electrode_area_cm2"] == 2.0
    assert source["impedance_factor_to_ohm"] == pytest.approx(0.5)


def test_magnitude_and_phase_inputs_use_the_declared_units(tmp_path):
    path = _write(tmp_path / "polar.csv", "Frequency,Zmod,Phase(deg)\n2,100,0\n0.5,200,-90\n")

    frame = bds.read_eis(path, frequency_unit="kHz", impedance_unit="mOhm")

    assert frame["Frequency_Hz"].to_list() == pytest.approx([2000.0, 500.0])
    assert frame["Zre_exp_Ohm"].to_list() == pytest.approx([0.1, 0.0], abs=1e-12)
    assert frame["Zim_exp_Ohm"].to_list() == pytest.approx([0.0, -0.2])
    source = _source(bds.convert_eis(path, tmp_path / "out.csv", frequency_unit="kHz", impedance_unit="mOhm"))
    assert source["form"] == "polar"
    assert source["phase_unit"] == "deg"
    assert source["phase_unit_source"] == "header"


def test_the_stored_imaginary_sign_is_recorded_per_file(tmp_path):
    negative = _write(tmp_path / "neg.csv", "Frequency,Zre,-Im(Z)\n10,0.1,0.01\n")
    positive = _write(tmp_path / "pos.csv", "Frequency,Zre,Im(Z)\n10,0.1,-0.01\n")

    negative_report = bds.convert_eis(negative, tmp_path / "a.csv")
    positive_report = bds.convert_eis(positive, tmp_path / "b.csv")

    assert _source(negative_report)["imaginary_stored_as"] == "-Im(Z)"
    assert _source(positive_report)["imaginary_stored_as"] == "Im(Z)"
    assert bds.read_eis(negative)["Zim_exp_Ohm"].to_list() == bds.read_eis(positive)["Zim_exp_Ohm"].to_list()


def _lookup_files(tmp_path, second_frequency="0.1"):
    impedance = _write(
        tmp_path / "impedance.csv",
        "MEASURE_ID,FREQUENCY_ID,IMPEDANCE_VALUE\nm1,0,(0.11-0.005j)\nm1,1,(0.12-0.006j)\n",
    )
    _write(tmp_path / "frequencies.csv", f"FREQUENCY_ID,FREQUENCY_VALUE\n0,0.05\n1,{second_frequency}\n")
    return impedance


def test_a_frequency_lookup_file_is_recorded_with_its_digest(tmp_path):
    impedance = _lookup_files(tmp_path)

    report = bds.convert_eis(impedance, tmp_path / "out.csv")
    (lookup,) = _issues(report, "eis-frequency-lookup")

    assert lookup.level == "info"
    assert lookup.details["file"] == "frequencies.csv"
    assert len(lookup.details["sha256"]) == 64
    assert lookup.details["role"] == "frequency lookup"
    assert json.loads(report.to_json())["issues"]  # serializable with details

    first = lookup.details["sha256"]
    _lookup_files(tmp_path, second_frequency="0.2")
    changed = bds.convert_eis(impedance, tmp_path / "out.csv")
    assert _issues(changed, "eis-frequency-lookup")[0].details["sha256"] != first


def test_a_missing_or_incomplete_frequency_lookup_is_refused(tmp_path):
    impedance = _lookup_files(tmp_path)
    _write(tmp_path / "frequencies.csv", "FREQUENCY_ID,FREQUENCY_VALUE\n0,0.05\n")
    with pytest.raises(ConversionError, match="no frequency value for FREQUENCY_ID 1"):
        bds.read_eis(impedance)

    (tmp_path / "frequencies.csv").unlink()
    with pytest.raises(ConversionError, match=r"no frequencies\.csv"):
        bds.read_eis(impedance)


def test_issues_without_details_serialize_as_before(tmp_path):
    issue = bds.reports.ValidationIssue("warning", "code", "message")

    assert issue.to_dict() == {"level": "warning", "code": "code", "message": "message", "column": None}
    report = bds.reports.ValidationReport(True, "eis-2026-05", 1, ["a"], [issue])
    assert report.to_dict()["issues"] == [issue.to_dict()]
    assert "details" not in json.dumps(report.to_dict())
    # a conversion report nests validation issues too
    path = _write(tmp_path / "cycling.csv", "test_time_s,current_a,voltage_v\n0,0,3.4\n1,0.1,3.5\n")
    conversion = bds.convert(path, tmp_path / "out.csv", strict=False)
    assert '"details": null' not in json.dumps(conversion.to_dict())


def test_the_command_line_accepts_declared_units(tmp_path):
    import subprocess
    import sys

    raw = _write(tmp_path / "asi.csv", "Frequency,Zre,Zim\n1,0.2,-0.02\n")
    out = tmp_path / "out.csv"
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "battery_data_steward.cli",
            "convert-eis",
            str(raw),
            str(out),
            "--frequency-unit",
            "kHz",
            "--impedance-unit",
            "Ohm*cm2",
            "--electrode-area-cm2",
            "2",
        ],
        capture_output=True,
        text=True,
        check=True,
    )

    report = json.loads(completed.stdout)
    (source,) = [issue for issue in report["issues"] if issue["code"] == "eis-source"]
    assert source["details"]["frequency_factor_to_hz"] == 1000.0
    assert bds.read_eis(out)["Zre_exp_Ohm"].to_list() == pytest.approx([0.1])


def test_a_phase_unit_the_header_contradicts_is_refused(tmp_path):
    path = _write(tmp_path / "polar.csv", "Frequency,Zmod,Phase(rad)\n10,1,-0.785398163\n1,2,-0.5\n")

    with pytest.raises(ConversionError, match=r"labelled in rad, but phase_unit='deg'"):
        bds.read_eis(path, phase_unit="deg")
    agreeing = bds.convert_eis(path, tmp_path / "out.csv", phase_unit="rad")
    assert _source(agreeing)["phase_unit_source"] == "header"
    frame = bds.read_eis(path)
    assert frame["Zim_exp_Ohm"].to_list()[0] == pytest.approx(-0.70710678, rel=1e-6)


def test_a_declared_phase_unit_applies_to_an_unlabelled_column(tmp_path):
    path = _write(tmp_path / "polar.csv", "Frequency,Zmod,Phase\n10,1,-0.785398163\n")

    source = _source(bds.convert_eis(path, tmp_path / "out.csv", phase_unit="rad"))
    assert source["phase_unit_source"] == "declared" and source["phase_unit"] == "rad"
    assumed = _source(bds.convert_eis(path, tmp_path / "out2.csv"))
    assert assumed["phase_unit_source"] == "assumed" and assumed["phase_unit"] == "deg"


def test_a_lookup_and_complex_values_are_recorded_as_the_files_own_columns(tmp_path):
    """BDS makes Frequency_Hz from FREQUENCY_ID and frequencies.csv, and Zre/Zim from IMPEDANCE_VALUE: the record
    names those columns, and no unit is taken from the names BDS gave its own columns."""
    impedance = _lookup_files(tmp_path)

    report = bds.convert_eis(impedance, tmp_path / "out.csv")
    (source,) = _issues(report, "eis-source")

    assert source.details["columns"] == {
        "frequency": "FREQUENCY_ID",
        "real": "IMPEDANCE_VALUE",
        "imaginary": "IMPEDANCE_VALUE",
    }
    assert source.details["frequency_unit_source"] == "assumed"
    assert source.details["impedance_unit_source"] == "assumed"
    assert source.details["imaginary_stored_as"] == "Im(Z)"
    assert source.details["generated"] == {
        "frequency": {
            "column": "Frequency_Hz",
            "from": "FREQUENCY_ID",
            "how": "looked up in frequencies.csv, column FREQUENCY_VALUE",
        },
        "real": {
            "column": "Zre_exp_Ohm",
            "from": "IMPEDANCE_VALUE",
            "how": "the real part of each complex value",
        },
        "imaginary": {
            "column": "Zim_exp_Ohm",
            "from": "IMPEDANCE_VALUE",
            "how": "the imaginary part of each complex value",
        },
    }
    assert "frequency from 'FREQUENCY_ID' (looked up in frequencies.csv" in source.message
    assert "real and imaginary parts from the complex values in 'IMPEDANCE_VALUE'" in source.message
    assert "'Frequency_Hz'" not in source.message and "'Zre_exp_Ohm'" not in source.message


def test_units_can_be_declared_for_a_lookup_and_complex_values(tmp_path):
    impedance = _lookup_files(tmp_path)

    report = bds.convert_eis(
        tmp_path / "impedance.csv", tmp_path / "out.csv", frequency_unit="kHz", impedance_unit="mOhm"
    )
    (source,) = _issues(report, "eis-source")
    frame = bds.read_eis(impedance, frequency_unit="kHz", impedance_unit="mOhm")

    assert (source.details["frequency_unit_source"], source.details["impedance_unit_source"]) == (
        "declared",
        "declared",
    )
    assert frame["Frequency_Hz"].to_list() == [100.0, 50.0]
    assert frame["Zre_exp_Ohm"].to_list() == pytest.approx([0.00012, 0.00011])


def test_complex_values_written_with_plus_minus_are_read(tmp_path):
    impedance = _write(
        tmp_path / "impedance.csv", "FREQUENCY_ID,IMPEDANCE_VALUE\n0,(0.11+-0.005j)\n1,0.12-0.006j\n"
    )
    _write(tmp_path / "frequencies.csv", "FREQUENCY_ID,FREQUENCY_VALUE\n0,0.05\n1,0.1\n")

    frame = bds.read_eis(impedance)

    assert frame["Zim_exp_Ohm"].to_list() == [-0.006, -0.005]


def test_a_table_with_named_columns_records_no_generated_columns(tmp_path):
    impedance = _write(
        tmp_path / "eis.csv", "Frequency/Hz,Re(Z)/Ohm,Im(Z)/Ohm\n0.1,0.11,-0.005\n1,0.10,-0.004\n"
    )

    (source,) = _issues(bds.convert_eis(impedance, tmp_path / "out.csv"), "eis-source")

    assert source.details["columns"] == {
        "frequency": "Frequency/Hz",
        "real": "Re(Z)/Ohm",
        "imaginary": "Im(Z)/Ohm",
    }
    assert "generated" not in source.details
    assert (source.details["frequency_unit_source"], source.details["impedance_unit_source"]) == (
        "header",
        "header",
    )


def test_a_file_that_gives_the_impedance_twice_is_refused_when_the_two_disagree(tmp_path):
    impedance = _write(
        tmp_path / "impedance.csv",
        "Frequency_Hz,IMPEDANCE_VALUE,Zre_exp_Ohm,Zim_exp_Ohm\n0.05,(0.11-0.005j),0.11,-0.005\n0.1,(0.12-0.006j),0.13,-0.006\n",
    )
    with pytest.raises(ConversionError, match=r"real parts disagree at parsed table row 2"):
        bds.read_eis(impedance)


def test_a_file_that_gives_the_impedance_twice_keeps_its_own_columns_when_they_agree(tmp_path):
    impedance = _write(
        tmp_path / "impedance.csv",
        "Frequency_Hz,IMPEDANCE_VALUE,Zre_exp_Ohm,Zim_exp_Ohm\n0.05,(0.11-0.005j),0.11,-0.005\n0.1,(0.12-0.006j),0.12,-0.006\n",
    )
    (source,) = _issues(bds.convert_eis(impedance, tmp_path / "out.csv"), "eis-source")
    assert source.details["columns"] == {
        "frequency": "Frequency_Hz",
        "real": "Zre_exp_Ohm",
        "imaginary": "Zim_exp_Ohm",
    }
    assert "generated" not in source.details
    assert source.details["outputs"]["Zre_exp_Ohm"] == {
        "from": ["Zre_exp_Ohm"],
        "kind": "read",
        "how": "as recorded",
    }


def test_the_record_says_how_each_column_was_made_from_a_lookup_and_complex_values(tmp_path):
    impedance = _lookup_files(tmp_path)
    (source,) = _issues(bds.convert_eis(impedance, tmp_path / "out.csv"), "eis-source")
    outputs = source.details["outputs"]
    assert outputs["Frequency_Hz"] == {
        "from": ["FREQUENCY_ID"],
        "kind": "looked_up",
        "how": "looked up in frequencies.csv, column FREQUENCY_VALUE",
    }
    assert outputs["Zre_exp_Ohm"] == {
        "from": ["IMPEDANCE_VALUE"],
        "kind": "parsed",
        "how": "the real part of each complex value",
    }
    assert outputs["-Zim_exp_Ohm"]["kind"] == outputs["Phase_exp_deg"]["kind"] == "computed"
    assert outputs["Phase_exp_deg"]["how"] == "atan2(Zim_exp_Ohm, Zre_exp_Ohm), in degrees"
    assert set(outputs) == set(bds.eis.EIS_GENERATED_COLUMNS)


def test_the_record_says_a_stored_minus_im_was_negated_and_a_unit_converted(tmp_path):
    impedance = _write(tmp_path / "eis.csv", "Frequency,Zre,-Im(Z)\n1000,100,5\n1,400,50\n")
    (source,) = _issues(
        bds.convert_eis(impedance, tmp_path / "out.csv", frequency_unit="kHz", impedance_unit="mOhm"),
        "eis-source",
    )
    outputs = source.details["outputs"]
    assert outputs["Frequency_Hz"] == {
        "from": ["Frequency"],
        "kind": "converted",
        "how": "multiplied by 1000 to give Hz",
    }
    assert outputs["Zim_exp_Ohm"]["kind"] == "converted"
    assert (
        outputs["Zim_exp_Ohm"]["how"] == "negated (the file stores -Im(Z)); multiplied by 0.001 to give ohm"
    )


@pytest.mark.parametrize(("header", "kind"), [("Phase(rad)", "converted"), ("Phase(deg)", "read")])
def test_the_record_of_a_polar_table_computes_the_parts_and_keeps_the_phase(tmp_path, header, kind):
    impedance = _write(tmp_path / "eis.csv", f"Frequency/Hz,|Z|/Ohm,{header}\n1000,0.1,-0.05\n1,0.4,-0.5\n")
    (source,) = _issues(bds.convert_eis(impedance, tmp_path / "out.csv"), "eis-source")
    outputs = source.details["outputs"]
    assert outputs["Zre_exp_Ohm"] == {
        "from": ["|Z|/Ohm", header],
        "kind": "computed",
        "how": "|Z| cos(phase)",
    }
    assert outputs["Phase_exp_deg"]["from"] == [header] and outputs["Phase_exp_deg"]["kind"] == kind


def test_zahner_binary_spectrum_is_refused_with_the_ascii_alternative(tmp_path):
    path = tmp_path / "V6_eis.ism"
    path.write_bytes(b"\x00\x00\xff\xff\xff\xfe\x00\x00\x00\x00\x002?\xb9\x99\x99\x99\x99\x99\x9a")

    assert bds.detect_kind(path).kind == "unsupported"
    with pytest.raises(ConversionError, match="Zahner Thales binary impedance file"):
        bds.read(path)


def test_digatron_eis_export_reads_the_measured_frequency_and_keeps_units_open(tmp_path):
    # semicolon export with a preamble and a units row that gives [EIS] instead of Hz or Ohm
    path = Path(__file__).parent / "fixtures" / "digatron" / "eis-export.csv"
    assert bds.detect_kind(path).kind == "eis"
    spectrum = bds.read_eis(path)
    assert spectrum.height == 54
    assert spectrum["Frequency_Hz"][0] == pytest.approx(6000.0)  # ActFreq, not SetFreq
    assert spectrum["Zre_exp_Ohm"][0] == pytest.approx(21.02476)
    assert spectrum["Zim_exp_Ohm"][0] == pytest.approx(8.97041)  # Zimg1 is Im(Z): inductive at 6 kHz
    assert spectrum["Zim_exp_Ohm"][-1] < 0

    source = _source(bds.convert_eis(path, tmp_path / "out.csv"))
    assert source["frequency_unit_source"] == "assumed"
    assert source["impedance_unit_source"] == "assumed"


def test_a_digatron_step_summary_with_zero_frequencies_is_not_a_spectrum(tmp_path):
    # the test-section summary beside the EIS exports: one row per step, every EIS value zero
    header = (
        (Path(__file__).parent / "fixtures" / "digatron" / "eis-export.csv").read_text().splitlines()[:31]
    )
    columns = header[29].split(";")
    row = dict.fromkeys(columns, "0")
    row.update({"Time Stamp": "4/27/2017 11:52:32 AM", "Step": "37", "Status": "EIS"})
    path = _write(
        tmp_path / "3541_TS000001.csv", "\n".join([*header, ";".join(row[c] for c in columns)]) + "\n"
    )

    kind = bds.detect_kind(path)

    assert kind.kind == "unsupported" and "not a spectrum" in kind.reason


def test_digatron_message_records_are_left_out_and_reported(tmp_path):
    lines = (Path(__file__).parent / "fixtures" / "digatron" / "eis-export.csv").read_text().splitlines()
    columns = lines[29].split(";")
    message = dict.fromkeys(columns, "")
    message.update({"Time Stamp": "5/5/2017 4:39:36 AM", "Step": "1", "Status": "MSG"})
    path = _write(
        tmp_path / "3576_EIS00006.csv",
        "\n".join([*lines[:31], ";".join(message[c] for c in columns), *lines[31:]]) + "\n",
    )

    spectrum = bds.read_eis(path)
    report = bds.convert_eis(path, tmp_path / "out.csv")

    assert spectrum.height == 54 and spectrum["Frequency_Hz"][0] == pytest.approx(6000.0)
    (issue,) = _issues(report, "eis-digatron-messages")
    assert issue.details["message_rows"] == 1 and issue.details["message_source_ranges"] == [[0, 0]]
