"""Headers made of a quantity symbol, an optional qualifier and a base unit (t_s, I_exp_A, V_V, T_degC), as scripts
and models export them: read as the canonical columns when the qualifier says measured, never when it says
simulated or modelled."""

from __future__ import annotations

import pytest

import bds
from battery_data_steward.exceptions import ConversionError
from battery_data_steward.schema import symbol_label, symbol_unit


@pytest.mark.parametrize(
    ("header", "label"),
    [
        ("t_s", "test_time_s"),
        ("time_s", "test_time_s"),
        ("I_A", "current_a"),
        ("i_a", "current_a"),
        ("I_exp_A", "current_a"),
        ("V_V", "voltage_v"),
        ("U_V", "voltage_v"),
        ("V_meas_V", "voltage_v"),
        ("T_degC", "temperature_t1_deg_c"),
        ("T_exp_degC", "temperature_t1_deg_c"),
        ("V_sim_V", None),
        ("I_model_A", None),
        ("T_sim_degC", None),
        ("Q_sim_W", None),
        ("t_ms", None),
        ("I_mA", None),
        ("SOC_sim", None),
        ("voltage", None),
    ],
)
def test_a_symbol_header_names_its_column_when_it_is_measured(header, label):
    assert symbol_label(header) == label


def test_the_unit_is_the_one_the_header_states():
    assert (symbol_unit("t_s"), symbol_unit("T_exp_degC"), symbol_unit("V_sim_V")) == ("s", "degC", None)


def test_a_file_with_measured_and_simulated_columns_is_read_from_the_measured_ones(tmp_path):
    path = tmp_path / "cell_1C_Dch.csv"
    path.write_text(
        "t_s,I_exp_A,V_exp_V,T_exp_degC,I_sim_A,V_sim_V,SOC_sim\n"
        "0,0,4.19,25,0,4.19,1\n1,-4.5,4.15,25,-4.4,4.16,0.999\n2,-4.5,4.14,25.1,-4.5,4.15,0.998\n",
        encoding="utf-8",
    )
    assert bds.detect_kind(path).kind == "timeseries"
    df, report = bds.read_with_report(path)
    sources = {p.column: (p.source, p.source_unit) for p in report.provenance}
    assert sources["voltage_v"] == ("V_exp_V", "V") and sources["current_a"] == ("I_exp_A", "A")
    assert sources["test_time_s"][0] == "t_s" and sources["temperature_t1_deg_c"] == ("T_exp_degC", "degC")
    assert df["voltage_v"].to_list() == [4.19, 4.15, 4.14]


def test_two_measured_symbol_headers_for_one_column_are_left_to_a_profile(tmp_path):
    path = tmp_path / "two.csv"
    path.write_text("t_s,V_exp_V,V_meas_V,I_exp_A\n0,4.1,4.1,0\n1,4.0,4.0,-1\n", encoding="utf-8")
    with pytest.raises(ConversionError, match="voltage_v"):
        bds.read_with_report(path)
