"""Key/value lines that some exports write above their column row."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def read_preamble(path: Path, header_row: int, *, encoding: str, separator: str) -> list[dict[str, Any]]:
    """Return each non-empty ``key<separator>value`` line above the column row with its one-based row."""
    entries = []
    with path.open(encoding=encoding, errors="replace", newline="") as handle:
        for row in range(1, header_row + 1):
            key, _, value = handle.readline().partition(separator)
            key, value = key.strip(), value.strip().strip(separator).strip()
            if key:
                entries.append({"key": key, "value": value, "at": {"file": path.name, "row": row}})
    return entries
