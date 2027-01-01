"""Maccor procedure files: detected as procedures and read into their programmed steps."""

import json
from pathlib import Path

import pytest

import bds
from battery_data_steward.exceptions import UnsupportedFormatError
from battery_data_steward.procedure import duration_seconds

FIXTURES = Path(__file__).parent / "fixtures" / "maccor" / "procedures"
EXP = FIXTURES / "EXP.000"
GOTO_END = FIXTURES / "goto_end_example.000"


def test_procedure_file_is_its_own_kind():
    kind = bds.detect_kind(EXP)
    assert kind.kind == "procedure"
    assert kind.evidence == {"procedure_format": "maccor-procedure-xml"}
    assert bds.detect_procedure(EXP) == "maccor-procedure-xml"


def test_procedure_named_like_documentation_is_still_read(tmp_path):
    named = tmp_path / "cycling procedure.000"
    named.write_bytes(GOTO_END.read_bytes())
    assert bds.detect_kind(named).kind == "procedure"


def test_steps_in_order_with_kinds_and_set_points():
    procedure = bds.read_procedure(EXP)
    assert procedure.format == "maccor-procedure-xml"
    assert procedure.issues == []
    assert len(procedure.steps) == 23
    assert [s.number for s in procedure.steps] == list(range(1, 24))
    first, discharge = procedure.steps[0], procedure.steps[1]
    assert (first.kind, first.type) == ("rest", "Rest")
    assert first.ends[0].quantity == "StepTime"
    assert (first.ends[0].value.value, first.ends[0].value.unit, first.ends[0].goto_step) == (5.0, "s", 2)
    assert first.ends[1].safety is True
    assert (discharge.kind, discharge.mode) == ("discharge", "current")
    assert (discharge.setpoint.text, discharge.setpoint.value, discharge.setpoint.unit) == (
        "2.0C",
        2.0,
        "C-rate",
    )
    assert procedure.steps[-1].kind == "end"


def test_voltage_limit_and_current_end_of_a_cc_cv_charge():
    charge = bds.read_procedure(EXP).steps[5]
    assert charge.kind == "charge"
    assert (charge.limits["voltage"].value, charge.limits["voltage"].unit) == (4.2, "V")
    end = charge.ends[0]
    assert (end.quantity, end.operator, end.value.value, end.value.unit) == ("Current", "<=", 0.5, "C-rate")


def test_loops_and_formulas_are_kept():
    steps = bds.read_procedure(EXP).steps
    starts = [s for s in steps if s.kind == "loop_start"]
    ends = [s for s in steps if s.kind == "loop_end"]
    assert [s.loop for s in starts] == ["2", "1"]
    assert {s.loop: s.ends[0].value.value for s in ends} == {"1": 30.0, "2": 20.0}
    function = next(s for s in steps if s.kind == "charge_function")
    assert function.setpoint.value is None and "CRATE" in function.setpoint.text


def test_amps_in_a_current_step_without_c_suffix():
    charge = bds.read_procedure(GOTO_END).steps[1]
    assert (charge.setpoint.value, charge.setpoint.unit) == (1.0, "A")
    assert charge.ends[0].value.value == 1.0 and charge.ends[0].value.unit == "s"


def test_procedure_round_trips_to_json():
    procedure = bds.read_procedure(GOTO_END)
    data = json.loads(json.dumps(procedure.to_dict()))
    assert data["steps"][0]["ends"][0]["value"] == {"text": "03:00:00", "value": 10800.0, "unit": "s"}
    assert data["sha256"] == "ad2c4ec809181c97b5690c126e79f171b8432f54a68253b5b23631a7f5c46174"
    assert procedure.summary() == {
        "format": "maccor-procedure-xml",
        "steps": 3,
        "kinds": {"rest": 1, "charge": 1, "end": 1},
    }


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("03:00:00", 10800.0),
        ("00:15:00", 900.0),
        ("::.01", 0.01),
        ("1:00:00:00", 86400.0),
        ("abc", None),
        ("5", None),
    ],
)
def test_duration_seconds(text, seconds):
    assert (
        duration_seconds(text) == pytest.approx(seconds)
        if seconds is not None
        else duration_seconds(text) is None
    )


def test_measurement_file_is_not_a_procedure(tmp_path):
    data = Path(__file__).parent / "fixtures" / "maccor" / "tab_export.txt"
    assert bds.detect_procedure(data) is None
    with pytest.raises(UnsupportedFormatError):
        bds.read_procedure(data)


def test_malformed_procedure_xml_is_refused(tmp_path):
    broken = tmp_path / "broken.000"
    broken.write_text(
        '<?maccor-application progid="Maccor Procedure File"?>\n<MaccorTestProcedure><ProcSteps>'
    )
    with pytest.raises(UnsupportedFormatError, match="not well-formed XML"):
        bds.read_procedure(broken)


def test_batch_convert_writes_the_programme(tmp_path):
    source = tmp_path / "in"
    source.mkdir()
    (source / "plan.000").write_bytes(GOTO_END.read_bytes())
    records = bds.batch_convert(source, tmp_path / "out")
    record = next(r for r in records if r["input_path"].endswith("plan.000"))
    assert record["record_type"] == "procedure" and record["status"] == "ok"
    written = json.loads(Path(record["output_path"]).read_text())
    assert written["format"] == "maccor-procedure-xml" and len(written["steps"]) == 3


def test_batch_convert_keeps_procedures_with_the_same_stem_apart(tmp_path):
    source = tmp_path / "in"
    source.mkdir()
    (source / "plan.000").write_bytes(GOTO_END.read_bytes())
    (source / "plan.001").write_bytes(EXP.read_bytes())
    records = bds.batch_convert(source, tmp_path / "out")
    assert [Path(record["output_path"]).name for record in records] == [
        "plan.procedure.json",
        "plan.001.procedure.json",
    ]
    for record, original in zip(records, (GOTO_END, EXP), strict=True):
        written = json.loads(Path(record["output_path"]).read_text())
        assert written["steps"] == bds.read_procedure(original).to_dict()["steps"]


def test_explain_and_doctor_name_the_procedure():
    assert bds.explain(EXP).status == "procedure"
    assert bds.doctor(EXP).status == "procedure"
