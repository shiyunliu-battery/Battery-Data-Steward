"""Zahner Thales binary impedance spectra (``.ism``).

Thales always saves a spectrum as ``.ism`` and, when Autolist is set, also as an ASCII list (``.txt`` or ``.csv``);
only the binary holds every digit (Zahner, *EIS* manual, "Autolist"). Zahner publishes the layout in its own reader,
``IsmImport`` of the MIT-licensed package ``zahner_analysis``
(https://github.com/Zahner-elektrik/Zahner-Analysis-Python). Everything is big-endian: a 6-byte version, a 6-byte
index of the last sample, then one array each for frequency (Hz), modulus (ohm), phase (rad) and time stamp (s since
1980) as 8-byte floats and significance (thousandths) as 2-byte integers. Twelve length-prefixed strings, a 2-byte
acquisition flag and 32 parameters follow, and then, when they were recorded, the voltage and current of each sample.

Every stored sample is returned in stored order, and the voltage and current with the signs stored, so a cell
connected the other way round has a negative voltage. Checked against Zahner's reader and the ASCII lists beside the
files in Battery Data Commons bdc_000412 and bdc_000426. All start with the same version bytes; a file with another
version is refused. Zahner's reader leaves out the frequencies measured again at the turn of a sweep unless asked for
them; here they stay.
"""

from __future__ import annotations

import math
import struct
from pathlib import Path
from typing import Any

import polars as pl

from .exceptions import UnsupportedFormatError

_VERSION = b"\x00\x00\xff\xff\xff\xfe"
_MAX_SAMPLES = 100_000
# date, system, potential, current, temperature, time window, four comments, electrode area, serial quantity
_STRINGS = 12
_DC_ACQUIRED = 0x8000  # in parameter 27, together with an acquisition flag above 256


def ism_signature(path: str | Path) -> bool:
    """Whether the file starts like a checked spectrum and is long enough for the samples it declares."""
    path = Path(path)
    with path.open("rb") as handle:
        head = handle.read(12)
    return _sample_count(head, path.stat().st_size) is not None


def _sample_count(head: bytes, size: int) -> int | None:
    if len(head) < 12 or head[:6] != _VERSION:
        return None
    count = int.from_bytes(head[6:12], "big", signed=True) + 1
    return count if 0 < count <= _MAX_SAMPLES and size >= 12 + count * (4 * 8 + 2) else None


def read_ism(path: str | Path) -> tuple[pl.DataFrame, dict[str, Any]]:
    path = Path(path)
    content = path.read_bytes()
    count = _sample_count(content[:12], len(content))
    if count is None:
        raise UnsupportedFormatError(
            f"{path.name} is cut short or not a Zahner Thales binary impedance file of the version BDS reads; "
            "read the ASCII list (.txt or .csv) Thales saves with it."
        )
    values = struct.unpack_from(f">{4 * count}d{count}h", content, 12)
    frequency, modulus, phase, stamp = (values[i * count : (i + 1) * count] for i in range(4))
    if not all(math.isfinite(f) and f > 0 for f in frequency) or not all(map(math.isfinite, modulus + phase)):
        raise UnsupportedFormatError(
            f"{path.name}: the samples of this Zahner Thales binary impedance file are not a spectrum; "
            "read the ASCII list (.txt or .csv) Thales saves with it."
        )
    data = pl.DataFrame(
        {
            "Number": range(1, count + 1),
            "Frequency/Hz": frequency,
            "Impedance/Ohm": modulus,
            "Phase/rad": phase,
            "Significance": [value / 1000 for value in values[4 * count :]],
            "Time/s": [value - min(stamp) for value in stamp],
        }
    )
    operating_point = _operating_point(content, 12 + count * (4 * 8 + 2), count)
    if operating_point is not None:
        data = data.with_columns(
            pl.Series("Voltage/V", operating_point[0::2]), pl.Series("Current/A", operating_point[1::2])
        )
    return data, {
        "source_format": "ism",
        "backend": "native",
        "raw_rows": data.height,
        "raw_columns": data.columns,
    }


def _operating_point(content: bytes, offset: int, count: int) -> tuple[float, ...] | None:
    """Voltage and current of each sample, alternating; None when the file does not hold them."""
    try:
        for _ in range(_STRINGS):
            (length,) = struct.unpack_from(">h", content, offset)
            if length < 0:
                return None
            offset += 2 + length
        (flag,) = struct.unpack_from(">h", content, offset)
        parameters = struct.unpack_from(">32d", content, offset + 2)
        if flag <= 256 or not int(parameters[27]) & _DC_ACQUIRED:
            return None
        return struct.unpack_from(f">{2 * count}d", content, offset + 2 + 32 * 8)
    except (struct.error, ValueError, OverflowError):
        return None
