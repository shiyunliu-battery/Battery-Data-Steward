"""Discover linked EC-Lab runs without conflating membership and clock order."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import islice
from pathlib import Path, PureWindowsPath
from typing import Any

from .adapters.biologic import _parse_biologic_datetime, _parse_biologic_header_metadata
from .eis import looks_like_eis_columns
from .exceptions import BatteryDataStewardError, ConversionError
from .io import read_biologic_mpr, read_text

RunInputs = str | Path | Sequence[str | Path]
# Older EC-Lab versions can omit the C before the channel. The per-loop
# export option adds a loop number after the channel.
_LINKED_NAME = re.compile(
    r"(?P<root>.+)_(?P<index>[0-9]+)_(?P<technique>[a-z][a-z0-9]*)"
    r"_(?:C(?P<bank>[a-z]?))?(?P<channel>[0-9]+)(?:_(?P<loop>[0-9]+))?$",
    re.IGNORECASE,
)
_SUFFIXES = {".mpt", ".mpr", ".mps"}
_CONTROL_TECHNIQUES = {"loop", "trigger in"}


@dataclass
class Segment:
    path: Path
    companion: Path | None
    root: str | None
    index: int | None
    technique: str | None
    channel: int | None
    loop: int | None
    kind: str
    acquisition: str | None
    device: str | None = None
    channel_header: str | None = None
    technique_started: str | None = None
    software: str | None = None
    loop_count: int | None = None
    settings_name: str | None = None
    problem: str | None = None
    technique_name: str | None = None
    channel_bank: str | None = None

    def evidence(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "alternative_format": str(self.companion) if self.companion else None,
            "technique_index": self.index,
            "technique_code": self.technique,
            "technique_name": self.technique_name,
            "data_kind": self.kind,
            "file_loop_index": self.loop,
            "recorded_loop_count": self.loop_count,
            "technique_started_at": self.technique_started,
            "software_version": self.software,
            "identification_problem": self.problem,
        }


@dataclass
class LinkedRun:
    segments: list[Segment]
    settings: Path | None
    planned: dict[int, str]
    blockers: list[str]

    def evidence(self) -> dict[str, Any]:
        first = self.segments[0]
        return {
            "name": first.root or first.path.stem,
            "acquisition_started_at": first.acquisition,
            "instrument": first.device,
            "channel": first.channel,
            "channel_bank": first.channel_bank,
            "channel_header": first.channel_header,
            "settings_path": str(self.settings) if self.settings else None,
            "planned_techniques": self.planned,
            "completeness_evidence": "settings" if self.planned else "supplied_files_only",
            "segments": [segment.evidence() for segment in self.segments],
            "can_check_for_stitching": not self.blockers,
            "blockers": self.blockers,
        }


def discover_biologic_runs(inputs: RunInputs) -> list[LinkedRun]:
    selected_settings: Path | None = None
    if isinstance(inputs, (str, Path)):
        source = Path(inputs).resolve()
        if source.is_dir():
            paths = list(source.rglob("*"))
        elif source.suffix.lower() == ".mps":
            selected_settings = source
            paths = list(source.parent.iterdir())
            if not source.is_file():
                raise ConversionError(f"EC-Lab settings file does not exist: {source}")
        else:
            paths = [source]
    else:
        paths = [Path(path).resolve() for path in inputs]

    same_stem: dict[Path, dict[str, Path]] = {}
    settings: dict[tuple[Path, str], Path] = {}
    for path in sorted(set(paths)):
        suffix = path.suffix.lower()
        if suffix not in _SUFFIXES:
            continue
        if not path.is_file():
            if not path.is_dir():
                raise ConversionError(f"EC-Lab input file does not exist: {path}")
            continue
        if suffix == ".mps":
            settings[path.parent, path.name.casefold()] = path
        else:
            representations = same_stem.setdefault(path.with_suffix(""), {})
            if suffix in representations:
                raise ConversionError(f"Multiple {suffix} representations for {path.stem}")
            representations[suffix] = path

    groups: dict[tuple[Any, ...], list[Segment]] = {}
    for formats in same_stem.values():
        text, binary = formats.get(".mpt"), formats.get(".mpr")
        if text is not None:
            segment = _text_segment(text, binary)
        elif binary is not None:
            if selected_settings:
                match = _LINKED_NAME.fullmatch(binary.stem)
                if not match or match["root"].casefold() != selected_settings.stem.casefold():
                    continue
            segment = _binary_segment(binary)
        else:
            continue
        if selected_settings and _matching_settings(segment, settings) != selected_settings:
            continue
        # An MPR's binary log gives the acquisition timestamp. It doesn't
        # expose the instrument/channel serials through the current reader.
        # Keep binary-only groups separate from groups with textual identity.
        key = (
            (
                segment.path.parent,
                segment.root.casefold(),
                segment.acquisition,
                segment.channel,
                segment.channel_bank,
                segment.device,
                segment.channel_header,
                segment.path.suffix.lower(),
            )
            if segment.root and segment.acquisition and segment.channel is not None
            else (segment.path,)
        )
        groups.setdefault(key, []).append(segment)

    result = []
    for segments in groups.values():
        segments.sort(key=lambda segment: (segment.loop or 0, segment.index or 0, segment.path))
        programme = _matching_settings(segments[0], settings)
        declared = _planned_techniques(programme)
        result.append(LinkedRun(segments, programme, declared, _blockers(segments, programme, declared)))
    return result


def _text_segment(path: Path, companion: Path | None) -> Segment:
    # Read the preamble up to the declared column-header row, not the data body.
    with path.open("rb") as source:
        first = source.readline()
        second = source.readline()
        count = re.search(rb"nb\s+header\s+lines\s*[:=]\s*(\d+)", second, re.IGNORECASE)
        if (
            not any(mark in first.lower() for mark in (b"ec-lab ascii file", b"bt-lab ascii file"))
            or not count
            or int(count[1]) < 3
        ):
            return Segment(path, companion, None, None, None, None, None, "unknown", None)
        data = b"".join(islice(source, int(count[1]) - 2))
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    header = _parse_biologic_header_metadata(text)
    original_name = PureWindowsPath(header.get("biologic_file", "")).stem
    match = _LINKED_NAME.fullmatch(original_name) or _LINKED_NAME.fullmatch(path.stem)
    channel_label = str(header.get("biologic_run_on_channel", ""))
    channel_id = re.match(r"(?:C(?=[A-Z]\d))?(?P<bank>[A-Z]?)(?P<number>\d+)", channel_label, re.IGNORECASE)
    device = header.get("biologic_device")
    raw_start = header.get("biologic_acquisition_started_at_raw", "")
    origin = _parse_biologic_datetime(raw_start) if re.search(r"\d{1,2}:\d{2}:\d{2}", raw_start) else None
    acquisition = origin.isoformat() if origin else None
    lines = text.splitlines()
    columns = lines[-1].strip().split("\t") if lines else []
    technique_name = next((line.strip() for line in lines[:-1] if line.strip()), "")
    kind = "eis" if looks_like_eis_columns(columns) else "timeseries"
    loop_count = re.match(r"\d+", str(header.get("biologic_number_of_loops", "")))
    if not (
        match
        and device
        and channel_id
        and int(match["channel"]) == int(channel_id["number"])
        and (not channel_id["bank"] or channel_id["bank"].upper() == (match["bank"] or "").upper())
    ):
        match = None
    return Segment(
        path,
        companion,
        match["root"] if match else None,
        int(match["index"]) if match else None,
        match["technique"] if match else None,
        int(channel_id["number"]) if channel_id else None,
        int(match["loop"]) if match and match["loop"] else None,
        kind,
        acquisition,
        device,
        channel_label or None,
        header.get("biologic_technique_started_at"),
        header.get("biologic_software_version"),
        int(loop_count[0]) if loop_count else None,
        PureWindowsPath(header.get("biologic_loaded_setting_file", "")).name or None,
        technique_name=technique_name if ":" not in technique_name else None,
        channel_bank=match["bank"].upper() if match and match["bank"] else None,
    )


def _binary_segment(path: Path) -> Segment:
    try:
        source = read_biologic_mpr(path)
    except (AssertionError, BatteryDataStewardError, KeyError, ValueError, OSError) as exc:
        return Segment(path, None, None, None, None, None, None, "unknown", None, problem=str(exc))
    match = _LINKED_NAME.fullmatch(path.stem)
    stamp = source.metadata.get("biologic_mpr_timestamp")
    acquisition = datetime.fromisoformat(stamp).isoformat() if stamp else None
    return Segment(
        path,
        None,
        match["root"] if match else None,
        int(match["index"]) if match else None,
        match["technique"] if match else None,
        int(match["channel"]) if match else None,
        int(match["loop"]) if match and match["loop"] else None,
        "eis" if looks_like_eis_columns(source.data.columns) else "timeseries",
        acquisition,
        loop_count=source.metadata.get("biologic_mpr_loop_count"),
        channel_bank=match["bank"].upper() if match and match["bank"] else None,
    )


def _matching_settings(segment: Segment, settings: dict[tuple[Path, str], Path]) -> Path | None:
    for name in (f"{segment.root}.mps" if segment.root else "", segment.settings_name or ""):
        if name and (path := settings.get((segment.path.parent, name.casefold()))) is not None:
            return path
    return None


def _planned_techniques(settings: Path | None) -> dict[int, str]:
    if settings is None:
        return {}
    text, _encoding = read_text(settings)
    planned = {
        int(match[0]): match[1].strip()
        for match in re.findall(
            r"^Technique\s*:\s*(\d+)[^\S\r\n]*\r?\n([^\r\n]+)", text, re.MULTILINE | re.IGNORECASE
        )
    }
    # A single-technique settings file has a valid EC-Lab header but does not
    # necessarily number its technique. The declaration alone isn't a plan.
    count = re.search(r"^Number of linked techniques\s*:\s*(\d+)", text, re.MULTILINE | re.IGNORECASE)
    if count and int(count[1]) != len(planned):
        return {}
    return planned


def _blockers(segments: list[Segment], programme: Path | None, planned: dict[int, str]) -> list[str]:
    first = segments[0]
    if not (first.root and first.acquisition and first.channel is not None):
        return [first.problem or "EC-Lab run identity is incomplete."]
    blockers = []
    if any(segment.kind != "timeseries" for segment in segments):
        blockers.append("The run contains a separate EIS measurement stream.")
    if any(segment.loop is not None or (segment.loop_count or 0) > 1 for segment in segments) or any(
        name.casefold() == "loop" for name in planned.values()
    ):
        blockers.append("The run contains linked loops. Keep technique and loop boundaries.")
    indices = [segment.index for segment in segments]
    if programme and not planned:
        blockers.append("The settings file does not provide a complete numbered technique list.")
    if planned:
        expected = sorted(
            index for index, name in planned.items() if name.casefold() not in _CONTROL_TECHNIQUES
        )
        if indices != expected:
            blockers.append(f"Observed technique numbers {indices} differ from settings {expected}.")
        for segment in segments:
            if (
                segment.index is not None
                and segment.index in planned
                and segment.technique_name
                and segment.technique_name.casefold().split() != planned[segment.index].casefold().split()
            ):
                blockers.append(f"Technique type in {segment.path.name} conflicts with settings.")
    elif any(index != expected for expected, index in enumerate(indices, 1)):
        blockers.append(f"Technique numbers are missing or repeated: {indices}.")
    if len(segments) < 2:
        blockers.append("Only one measured technique is available.")
    return blockers
