"""Read explicitly selected electrical channels from an ASAM MDF 4 file."""

from __future__ import annotations

from importlib import import_module
from pathlib import Path
from typing import Any

import polars as pl

from .exceptions import UnsupportedFeatureError, UnsupportedFormatError

ESD_PROGRAM = "ESD"  # program identifier of Keysight Energy Storage Discover
_ROLES = (
    ("voltage_v", "V", "Voltage [V]"),
    ("current_a", "A", "Current [A]"),
    ("ambient_temperature_deg_c", "°C", "Ambient Temperature [°C]"),
)


def mdf4_signature(path: Path) -> str | None:
    """Read the MDF identification block without opening the measurement groups."""
    with path.open("rb") as source:
        header = source.read(16)
    if header[:8] == b"MDF     " and header[8:10] == b"4.":
        return header[8:16].decode("ascii", errors="replace").strip()
    return None


def mdf4_program(path: Path) -> str:
    """The program that wrote the file, from the same identification block."""
    with path.open("rb") as source:
        return source.read(24)[16:24].decode("ascii", errors="replace").strip(" \0")


def _channel_address(mdf: Any, role: str, selector: Any) -> tuple[str, int, int]:
    if isinstance(selector, str) and selector.strip():
        found = mdf.whereis(selector)
        if len(found) == 1:
            group, index = found[0]
            return selector, group, index
        if found:
            raise UnsupportedFormatError(
                f"MDF channel {selector!r} for {role} occurs at {found}. Declare its group and index in mdf_channels."
            )
        raise UnsupportedFormatError(f"MDF channel {selector!r} for {role} was not found.")
    if isinstance(selector, dict):
        name, group, index = (selector.get(key) for key in ("name", "group", "index"))
        if isinstance(name, str) and type(group) is int and type(index) is int:
            if (group, index) not in mdf.whereis(name):
                raise UnsupportedFormatError(
                    f"MDF channel {name!r} is absent at group {group}, index {index}."
                )
            return name, group, index
    raise UnsupportedFormatError(f"mdf_channels.{role} must be a channel name or a name/group/index mapping.")


def read_mdf4(path: Path, selectors: Any) -> tuple[pl.DataFrame, dict[str, Any]]:
    """Read physical channel values on an identical native time grid."""
    if mdf4_signature(path) is None:
        raise UnsupportedFormatError(f"Expected an ASAM MDF 4 identification block in {path}.")
    if not isinstance(selectors, dict) or not {"voltage_v", "current_a"} <= selectors.keys():
        raise UnsupportedFormatError(
            "MDF 4 requires a profile with mdf_channels.voltage_v and mdf_channels.current_a."
        )
    try:
        reader = import_module("asammdf")
    except ImportError as exc:
        raise UnsupportedFeatureError("MDF 4 reading requires battery-data-steward[mdf].") from exc
    import numpy as np

    source_channels = {}
    values = {}
    time = None
    with reader.MDF(path) as mdf:
        for role, unit, column in _ROLES:
            selector = selectors.get(role)
            if role == "ambient_temperature_deg_c" and (
                selector is None or (isinstance(selector, str) and not mdf.whereis(selector))
            ):
                continue  # optional: a chamber sensor is not always recorded
            name, group, index = _channel_address(mdf, role, selector)
            signal = mdf.get(name, group=group, index=index, raw=False, ignore_invalidation_bits=True)
            if signal.unit.strip() != unit:
                raise UnsupportedFormatError(
                    f"MDF channel {name!r} must declare {unit}; encountered {signal.unit!r}."
                )
            clock = signal.master_metadata
            samples = signal.samples
            if clock is None or clock[1] != 1 or samples.ndim != 1 or samples.dtype.kind not in "iuf":
                raise UnsupportedFormatError(
                    f"MDF channel {name!r} needs scalar numeric values on a time master."
                )
            if len(samples) == 0 or len(samples) != len(signal.timestamps):
                raise UnsupportedFormatError(f"MDF channel {name!r} has no complete sample/time pairs.")
            if time is not None and not np.array_equal(time, signal.timestamps):
                raise UnsupportedFormatError(
                    "The selected MDF voltage and current clocks differ. Select channels on the same native time grid."
                )
            time = signal.timestamps
            flags = signal.invalidation_bits
            invalid_count = int(np.count_nonzero(flags)) if flags is not None else 0
            source_channels[role] = {
                "name": name,
                "group": group,
                "index": index,
                "unit": unit,
                "time_master": clock[0],
                "invalid_samples": invalid_count,
            }
            measured = pl.Series(column, samples)
            if invalid_count:
                mask = pl.Series(flags)
                values[f"MDF {role} recorded"] = measured
                values[f"MDF {role} invalid"] = mask
                measured = measured.set(mask, None)
            values[column] = measured
        frame = pl.DataFrame({"Test Time [s]": time, **values})
        context = {
            "source_file": path.name,
            "mdf_version": mdf.version,
            "start_time": mdf.header.start_time.isoformat(),
            "program": mdf4_program(path),
            "channels": source_channels,
            "channels_not_read": sorted(
                name
                for name, addresses in mdf.channels_db.items()
                if not {(c["group"], c["index"]) for c in source_channels.values()} & set(addresses)
                and any(mdf.masters_db.get(group) != index for group, index in addresses)
            ),
            "clock": "Native time master in seconds relative to the MDF header start time.",
        }
    return frame, {
        "source_format": "asam-mdf",
        "backend": "asammdf",
        "raw_rows": frame.height,
        "raw_columns": list(frame.columns),
        "source_context": {"mdf": context},
    }
