"""Read a tester's procedure file: the steps the instrument was told to run.

A procedure (or schedule) file is not measurement data. It holds the programme: each step's type and set point,
the conditions that end it and the step that follows, the voltage or current limits, and how often the
instrument reports. A reader can set the programme beside the recorded steps; BDS itself does not compare them.

Supported: Maccor procedure files written as XML (``<MaccorTestProcedure>``, usually named ``*.000``).

Values are kept as written in the file (``text``) next to BDS's reading of them. BDS reads a number in the unit
of the step mode (A for a current step, V for a voltage step, W for power, ohm for resistance), a ``C`` suffix
as a C-rate, and ``hh:mm:ss`` (optionally ``d:hh:mm:ss``, empty fields as zero) as a duration. That reading
follows the files, not the instrument's documentation; a value BDS cannot read keeps its text and has no
number. Formulas and waveform names are kept as text.
"""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .exceptions import FileIOError, UnsupportedFormatError

MACCOR_FORMAT = "maccor-procedure-xml"
_MACCOR_MARKERS = ("<maccortestprocedure", "maccor procedure file")
_SNIFF_BYTES = 8192

# Maccor step types as they appear in the files (spaces trimmed, case ignored) and what BDS calls them.
_MACCOR_KINDS = {
    "rest": "rest",
    "charge": "charge",
    "dischrge": "discharge",
    "discharge": "discharge",
    "advcycle": "advance_cycle",
    "end": "end",
    "chg func": "charge_function",
    "dis func": "discharge_function",
    "fastwave": "waveform",
}
_MODE_UNITS = {"current": "A", "voltage": "V", "power": "W", "resistance": "ohm"}
_END_UNITS = {"voltage": "V", "current": "A", "power": "W", "capacity": "Ah", "energy": "Wh"}
_NUMBER = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$")
_C_RATE = re.compile(r"^([+-]?(?:\d+\.?\d*|\.\d+))\s*[cC]$")
_LOOP = re.compile(r"^(do|loop)\s*(\S+)$", re.IGNORECASE)

QUANTITY_BASIS = (
    "BDS reads a number in the unit of the step mode (A, V, W, ohm), a 'C' suffix as a C-rate and hh:mm:ss as "
    "a duration; this follows the files, not the instrument's documentation."
)


@dataclass
class ProcedureValue:
    """One value of the file: its text and, where BDS can read it, a number with a unit."""

    text: str
    value: float | None = None
    unit: str | None = None  # "A", "V", "W", "ohm", "Ah", "Wh", "s", "C-rate", "count"


@dataclass
class ProcedureEnd:
    """A condition that ends the step, and the step the instrument goes to when it is met."""

    quantity: str  # as written, e.g. "StepTime", "Voltage", "Current", "Loop Cnt"
    operator: str | None
    value: ProcedureValue
    goto_step: int | None
    safety: bool = False  # Maccor ChanSafetyEnd: a protection limit rather than the planned end


@dataclass
class ProcedureStep:
    number: int  # 1-based, in file order (the numbering the instrument's step column uses)
    type: str  # as written, spaces trimmed
    kind: str  # rest, charge, discharge, loop_start, loop_end, advance_cycle, end, charge_function, ...
    mode: str | None = None  # current, voltage, power, resistance
    setpoint: ProcedureValue | None = None
    limits: dict[str, ProcedureValue] = field(default_factory=dict)
    ends: list[ProcedureEnd] = field(default_factory=list)
    reports: list[dict[str, Any]] = field(default_factory=list)
    loop: str | None = None  # the loop label of a Do/Loop step ("1", "2", "Test")
    note: str | None = None


@dataclass
class Procedure:
    format: str
    path: str
    sha256: str
    steps: list[ProcedureStep]
    description: str | None = None
    version: dict[str, Any] = field(default_factory=dict)
    quantity_basis: str = QUANTITY_BASIS
    issues: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def summary(self) -> dict[str, Any]:
        kinds: dict[str, int] = {}
        for step in self.steps:
            kinds[step.kind] = kinds.get(step.kind, 0) + 1
        return {"format": self.format, "steps": len(self.steps), "kinds": kinds}


def detect_procedure(path: str | Path) -> str | None:
    """The procedure format of a file, or None when it is not a procedure file BDS reads."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(_SNIFF_BYTES).decode("utf-8", errors="ignore").lower()
    except OSError:
        return None
    return MACCOR_FORMAT if any(marker in head for marker in _MACCOR_MARKERS) else None


def read_procedure(path: str | Path) -> Procedure:
    """Read a procedure file into its steps. Raises UnsupportedFormatError for a file BDS cannot read as one."""
    source = Path(path)
    if not source.is_file():
        raise FileIOError(f"Input path is not a file: {source}")
    if detect_procedure(source) != MACCOR_FORMAT:
        raise UnsupportedFormatError(
            f"{source.name} is not a procedure file BDS reads (Maccor procedure XML)."
        )
    data = source.read_bytes()
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise UnsupportedFormatError(
            f"{source.name}: Maccor procedure file is not well-formed XML ({exc}); binary procedure files are not read."
        ) from exc
    if root.tag != "MaccorTestProcedure":
        raise UnsupportedFormatError(
            f"{source.name}: root element is <{root.tag}>, not <MaccorTestProcedure>."
        )
    procedure = Procedure(
        format=MACCOR_FORMAT,
        path=str(source),
        sha256=hashlib.sha256(data).hexdigest(),
        steps=[],
        description=_text(root.find("header/ProcDesc/desc")),
        version=_version(root.find("header")),
    )
    steps = root.find("ProcSteps")
    if steps is None:
        procedure.issues.append("the file has no <ProcSteps> element: no steps were read")
        return procedure
    for number, element in enumerate(steps.findall("TestStep"), start=1):
        procedure.steps.append(_maccor_step(number, element, procedure.issues))
    count = len(procedure.steps)
    for step in procedure.steps:
        for end in step.ends:
            if end.goto_step is not None and not 1 <= end.goto_step <= count:
                procedure.issues.append(
                    f"step {step.number}: an end condition goes to step {end.goto_step}, outside the {count} steps"
                )
    return procedure


def _text(element: ET.Element | None) -> str | None:
    if element is None or element.text is None:
        return None
    text = element.text.strip()
    return text or None


def _version(header: ET.Element | None) -> dict[str, Any]:
    if header is None:
        return {}
    out: dict[str, Any] = {}
    build = header.find("BuildTestVersion")
    if build is not None:
        parts = [_text(build.find(key)) for key in ("major", "minor", "release", "build")]
        if all(parts):
            out["build_test"] = ".".join(str(p) for p in parts)
    file_format = _text(header.find("FileFormatVersion/BTVersion"))
    if file_format:
        out["file_format"] = file_format
    return out


def duration_seconds(text: str) -> float | None:
    """Seconds of a Maccor time value: ``hh:mm:ss``, ``d:hh:mm:ss``, ``::.01``; None when it is not one."""
    parts = text.strip().split(":")
    if len(parts) < 2 or len(parts) > 4:
        return None
    scale = (1.0, 60.0, 3600.0, 86400.0)
    total = 0.0
    for index, part in enumerate(reversed(parts)):
        part = part.strip()
        if not part:
            continue
        if not _NUMBER.match(part):
            return None
        total += float(part) * scale[index]
    return total


def _value(text: str | None, unit: str | None, *, duration: bool = False) -> ProcedureValue:
    raw = (text or "").strip()
    if duration:
        seconds = duration_seconds(raw)
        return ProcedureValue(raw, seconds, "s" if seconds is not None else None)
    rate = _C_RATE.match(raw)
    if rate:
        return ProcedureValue(raw, float(rate.group(1)), "C-rate")
    if _NUMBER.match(raw):
        return ProcedureValue(raw, float(raw), unit)
    return ProcedureValue(raw)


def _int(text: str | None) -> int | None:
    raw = (text or "").strip()
    return int(raw) if raw.isdigit() else None


def _maccor_step(number: int, element: ET.Element, issues: list[str]) -> ProcedureStep:
    step_type = _text(element.find("StepType")) or ""
    lowered = re.sub(r"\s+", " ", step_type.lower())
    loop = _LOOP.match(lowered)
    if loop:
        kind = "loop_start" if loop.group(1) == "do" else "loop_end"
        label = step_type.split(None, 1)[1] if " " in step_type.strip() else loop.group(2)
    else:
        kind = _MACCOR_KINDS.get(lowered, "other")
        label = None
        if kind == "other" and step_type:
            issues.append(f"step {number}: step type {step_type!r} is not one BDS names; kept as written")
    mode_text = _text(element.find("StepMode"))
    mode = mode_text.lower() if mode_text else None
    step = ProcedureStep(
        number=number, type=step_type, kind=kind, mode=mode, loop=label, note=_text(element.find("StepNote"))
    )
    value_text = _text(element.find("StepValue"))
    if value_text is not None:
        step.setpoint = _value(value_text, _MODE_UNITS.get(mode or ""))
    limits = element.find("Limits")
    if limits is not None:
        for limit in limits:
            name = limit.tag.lower()
            step.limits[name] = _value(limit.text, _MODE_UNITS.get(name))
    ends = element.find("Ends")
    if ends is not None:
        for end in ends.findall("EndEntry"):
            quantity = _text(end.find("EndType")) or ""
            q = quantity.lower()
            if q in ("steptime", "testtime"):
                value = _value(end.findtext("Value"), None, duration=True)
            elif q == "loop cnt":
                value = _value(end.findtext("Value"), "count")
            else:
                value = _value(end.findtext("Value"), _END_UNITS.get(q))
            step.ends.append(
                ProcedureEnd(
                    quantity=quantity,
                    operator=_text(end.find("Oper")),
                    value=value,
                    goto_step=_int(end.findtext("Step")),
                    safety=(_text(end.find("ChanSafetyEnd")) or "").lower() == "true",
                )
            )
    reports = element.find("Reports")
    if reports is not None:
        for report in reports.findall("ReportEntry"):
            quantity = _text(report.find("ReportType")) or ""
            duration = quantity.lower() in ("steptime", "testtime")
            interval = _value(report.findtext("Value"), _END_UNITS.get(quantity.lower()), duration=duration)
            step.reports.append({"quantity": quantity, "every": asdict(interval)})
    return step
