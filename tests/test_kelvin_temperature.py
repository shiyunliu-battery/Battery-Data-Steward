"""Temperature columns recorded in kelvin are recognised and converted to degrees Celsius."""

from __future__ import annotations

import pytest

import battery_data_steward as bds
from battery_data_steward.adapters import normalization
from battery_data_steward.schema import CANONICAL_COLUMNS


def _write(tmp_path, header: str, temperatures: list[float]):
    path = tmp_path / "cell.csv"
    rows = [header]
    for index, value in enumerate(temperatures):
        rows.append(f"{index + 1},{0.5 if index else 0.0},{3.6 + 0.01 * index},{value}")
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "temperature_header",
    ["Temperature_K", "Temperature (K)", "Temperature[K]", "Temperature/K", "Temperature (kelvin)"],
)
def test_a_kelvin_temperature_column_is_read_in_celsius(tmp_path, temperature_header):
    path = _write(tmp_path, f"Time_s,Current_A,Voltage_V,{temperature_header}", [300.15, 301.15, 298.15])

    frame, report = bds.read_with_report(path, cycler="generic", keep_raw=True)

    assert frame["ambient_temperature_deg_c"].to_list() == pytest.approx([27.0, 28.0, 25.0])
    assert f"raw:{temperature_header}" not in frame.columns
    provenance = {item.column: item for item in report.provenance}["ambient_temperature_deg_c"]
    assert provenance.source == temperature_header
    assert provenance.transform == "unit conversion K to degC (-273.15)"


def test_a_profile_mapped_kelvin_column_is_converted(tmp_path):
    path = _write(tmp_path, "Time_s,Current_A,Voltage_V,Cell surface K", [300.15, 301.15, 298.15])
    profile = {"columns": {"temperature_t1_deg_c": "Cell surface K"}}

    frame = bds.read(path, cycler="generic", profile=profile)

    assert frame["temperature_t1_deg_c"].to_list() == pytest.approx([27.0, 28.0, 25.0])


def test_a_celsius_column_is_unchanged_beside_a_kelvin_one(tmp_path):
    path = tmp_path / "cell.csv"
    path.write_text(
        "Time_s,Current_A,Voltage_V,Temperature (C),Temperature_K\n1,0,3.6,25.0,300.0\n2,0.5,3.61,25.5,301.0\n",
        encoding="utf-8",
    )

    frame = bds.read(path, cycler="generic", keep_raw=True)

    assert frame["ambient_temperature_deg_c"].to_list() == pytest.approx([25.0, 25.5])
    assert frame["raw:Temperature_K"].to_list() == pytest.approx([300.0, 301.0])


def test_a_temperature_in_an_unconverted_unit_is_kept_with_a_warning(tmp_path):
    path = _write(tmp_path, "Time_s,Current_A,Voltage_V,Temperature (degF)", [77.0, 78.0, 79.0])
    profile = {"columns": {"ambient_temperature_deg_c": "Temperature (degF)"}}

    frame, report = bds.read_with_report(path, cycler="generic", profile=profile)

    assert frame["ambient_temperature_deg_c"].to_list() == pytest.approx([77.0, 78.0, 79.0])
    assert any(
        "Temperature (degF)" in warning and "neither Celsius nor kelvin" in warning
        for warning in report.warnings
    )


def test_headers_that_only_end_in_k_are_not_read_as_kelvin():
    for header in ("Peak", "Stack", "TK", "Temperature", "Temperature(C)"):
        assert normalization._kelvin_base(header) is None


def test_every_celsius_alias_converts_without_a_warning():
    for spec in CANONICAL_COLUMNS:
        if spec.unit != "degC":
            continue
        for alias in spec.aliases:
            unit = normalization._source_unit(alias)
            assert normalization._kelvin_base(alias) is None, alias
            assert normalization._celsius_offset(unit) == 0.0 or (unit or "").isdigit(), (alias, unit)
