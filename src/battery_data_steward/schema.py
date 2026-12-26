"""Pinned canonical schema definitions used by the package."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass

BDS_SCHEMA_VERSION = "bds-2026-05"
SOURCE_TIME_TIE = "Source Time Tie"
BDF_SCHEMA_VERSION = "bdf-2026-05"
LEGACY_SCHEMA_VERSIONS = (BDF_SCHEMA_VERSION,)
SUPPORTED_SCHEMA_VERSIONS = (BDS_SCHEMA_VERSION, *LEGACY_SCHEMA_VERSIONS)


@dataclass(frozen=True)
class ColumnSpec:
    label: str
    machine_name: str
    unit: str
    required: bool = False
    description: str = ""
    aliases: tuple[str, ...] = ()


CANONICAL_COLUMNS: tuple[ColumnSpec, ...] = (
    ColumnSpec(
        "test_time_s",
        "test_time_s",
        "s",
        True,
        "Elapsed time since the start of the test.",
        (
            "Test Time / s",
            "test_time_second",
            "Test Time",
            "Test Time(s)",
            "Test Time (s)",
            "Total Time",
            "Total Time(s)",
            "TotalTime(s)",
            "TotalTime_S",
            "Testtime",
            "Testtime(s)",
            "TotTime(H:M:S)",
            "Programmdauer",
            "test_time",
            "Test_Time",
            "Time",
            "Time[s]",
            "Time(s)",
            "Time [s]",
            "Time [min]",
            "Time [h]:mm:ss",
            "time/s",
            "t_s",
            "Prog Time",
            "Program Time",
            "run_time",
            "Test (Sec)",
            "TestTime",
            "TestTime(s)",
            "Run Time",
            "Run Time (h)",
            "test_time_millisecond",
            "time (s)",
            "time__s",
            "h_test_time__s",
            "Time [hours]",
            "~Time[h]",
            "总时间(s)",
            "测试时间(s)",
        ),
    ),
    ColumnSpec(
        "voltage_v",
        "voltage_v",
        "V",
        True,
        "Instantaneous voltage.",
        (
            "Voltage / V",
            "voltage_volt",
            "Voltage",
            "Voltage(V)",
            "Voltage (V)",
            "Voltage (mV)",
            "Spannung(V)",
            "Voltage [V]",
            "Voltage[V]",
            "Volts",
            "Potential[V]",
            "Potential(V)",
            "Potential (V)",
            "Ecell/V",
            "Ecell_V",
            "Ewe/V",
            "Ewe_V",
            "Ewe/V vs.",
            "c_vol",
            "<V>/V",
            "voltage_volt",
            "voltage__V",
            "h_potential__V",
            "U[V]",
            "U(V)",
            "U_Battery",
            "Channel Voltage",
            "voltage_V",
            "WE(1).Potential (V)",
            "Potential (V)",
            "V5 (mV)",
            "V5 (V)",
            "VB",
            "pack voltage(V)",
            "pack_V",
            "Vol.mV",
            "pack volage(V)",
            "电压(V)",
            "实际电压(V)",
        ),
    ),
    ColumnSpec(
        "current_a",
        "current_a",
        "A",
        True,
        "Instantaneous current.",
        (
            "Current / A",
            "current_ampere",
            "Current",
            "Current(A)",
            "Current (A)",
            "Current [A]",
            "Current[A]",
            "Current(mA)",
            "Current (mA)",
            "Current (µA)",
            "Current (μA)",
            "Strom(A)",
            "Current[mA]",
            "Cur(mA)",
            "Cur.mA",
            "Amps",
            "I/A",
            "<I>/A",
            "I/mA",
            "<I>/mA",
            "c_cur",
            "current_ampere",
            "current__A",
            "h_current__A",
            "I[A]",
            "I(A)",
            "I_Battery",
            "I (A)",
            "Channel Current",
            "current_A",
            "WE(1).Current (A)",
            "current load",
            "电流(A)",
            "电流(mA)",
            "实际电流(A)",
        ),
    ),
    ColumnSpec(
        "unix_time_s",
        "unix_time_s",
        "s",
        False,
        "UTC Unix timestamp.",
        (
            "Unix Time / s",
            "unix_time_second",
            "Unix Time",
            "Timestamp",
            "DateTime",
            "Datetime",
            "Date Time",
            "Date and Time",
            "Realtime",
            "Date",
            "sampling time",
        ),
    ),
    ColumnSpec(
        "date_time",
        "date_time",
        "",
        False,
        "ISO-8601 timestamp extension column.",
        (
            "Date Time ISO",
            "date_time_iso",
            "DateTime",
            "Datetime",
            "Date Time",
            "Date and Time",
            "Realtime",
            "Absolute Time",
            "绝对时间",
            "DPt Time",
            "Date",
            "sampling time",
        ),
    ),
    ColumnSpec(
        "cycle_index",
        "cycle_index",
        "1",
        False,
        "Monotonically increasing cycle index.",
        (
            "Cycle Count / 1",
            "cycle_count",
            "Cycle Count",
            "Cycle",
            "Cycle ID",
            "Cycle_Index",
            "Cycle Index",
            "cycle_index",
            "Cyc#",
            "Cycle Number",
            "CurCycle",
            "Number_of_Cycle",
        ),
    ),
    ColumnSpec(
        "step_index",
        "step_index",
        "1",
        False,
        "Monotonically increasing step index.",
        (
            "Step Count / 1",
            "step_count",
            "Step Count",
            "Step",
            "Step ID",
            "Step_Index",
            "Step Index",
            "Step Number",
            "StepNo",
            "Ns",
        ),
    ),
    # What the tester says about a step. Only its adapter fills these: vendors use the same headers differently.
    ColumnSpec("loop_index", "loop_index", "1", description="The tester's own loop counter; it can restart."),
    ColumnSpec("step_label", "step_label", "", description="The step type as the tester names it."),
    ColumnSpec(
        "step_end",
        "step_end",
        "",
        description="Why the step ended, on its last record: time, voltage, current, capacity, function, "
        "aborted or error.",
    ),
    ColumnSpec(
        "record_index",
        "record_index",
        "1",
        False,
        "Point index within a step.",
        (
            "Record Index / 1",
            "Step Index / 1",
            "Record Count / 1",
            "Record Index",
            "data_point_index",
            "DataPoint",
            "Data Point",
            "Record",
            "Record ID",
            "Record Index",
            "data_point",
            "Data_Point",
            "Rec#",
            "Record_number",
            "DataSequence",
            "记录号",
        ),
    ),
    ColumnSpec(
        "step_time_s",
        "step_time_s",
        "s",
        False,
        "Elapsed time within the active step.",
        (
            "Step Time / s",
            "step_time_second",
            "Step Time",
            "Step (Sec)",
            "Step Time(s)",
            "Step_Time",
            "Step Time (s)",
            "Step Time (h)",
            "Time(s)",
            "Time(h:min:s.ms)",
            "StepTime(s)",
            "StepTime",
            "StepTime(H:M:S)",
            "step time/s",
            "State Time(s)",
            "Relative Time(s)",
            "Relative_Time_h_min_s.ms_",
            "t-Step[h]",
            "t-Set[h]",
            "时间(s)",
        ),
    ),
    ColumnSpec(
        "ambient_temperature_deg_c",
        "ambient_temperature_deg_c",
        "degC",
        False,
        "Ambient or chamber temperature.",
        (
            "Ambient Temperature / degC",
            "ambient_temperature_celsius",
            "Temperature",
            "Temperature(C)",
            "Temperature (C)",
            "Temperature(°C)",
            "Temperature[°C]",
            "Temperature/°C",
            "Temperature/Â°C",
            "Temperature [degC]",
            "Temperature 1 (degC)",
            "Aux_Temperature_1 (C)",
            "Aux_Temperature(C)_1",
            "Aux_Temperature(degC)_1",
            "Aux_Temperature(°C)_1",
            "Aux_Temperature(Â°C)_1",
            "Aux_Temperature(Ąć)_1",
            "Aux_Temperature(¡æ)_1",
            "Circuit Temperature (°C)",
            "c_temp",
            "c_surf_temp",
            "amb_temp",
            "Temp 1",
            "Temp(C)",
            "T/°C",
            "T1[°C]",
            "T1[degC]",
            "Temperature_1",
            "temperature_C",
            "TB",
            "Temp[1](C)",
            "温度(°C)",
        ),
    ),
    ColumnSpec(
        "temperature_t1_deg_c",
        "temperature_t1_deg_c",
        "degC",
        False,
        "Surface temperature sensor T1.",
        (
            "Temperature T1 / degC",
            "Surface Temperature T1 / degC",
            "temperature_t1_celsius",
            "T1",
            "Temperature 1",
            "Surface Temperature T1",
        ),
    ),
    ColumnSpec(
        "charge_capacity_ah",
        "charge_capacity_ah",
        "Ah",
        False,
        "Capacity accumulated during charge.",
        (
            "Charging Capacity / Ah",
            "charging_capacity_ah",
            "Charging Capacity (Ah)",
            "Charge Capacity",
            "Charge Capacity(Ah)",
            "Charge Capacity (Ah)",
            "Charge Capacity(mAh)",
            "Capacitance_Chg(mAh)",
            "Chg.Capacity(mAh)",
            "Charge_Capacity",
            "Charge_Capacity (Ah)",
            "Chg Capacity (Ah)",
            "Chg Capacity (AHr)",
            "Char. Cap.(Ah)",
            "KAPA_CC(Ah)",
            "KAPA_CV(Ah)",
            "Q charge/mA.h",
        ),
    ),
    ColumnSpec(
        "discharge_capacity_ah",
        "discharge_capacity_ah",
        "Ah",
        False,
        "Capacity accumulated during discharge.",
        (
            "Discharging Capacity / Ah",
            "discharging_capacity_ah",
            "Discharging Capacity (Ah)",
            "Discharge Capacity",
            "Discharge Capacity(Ah)",
            "Discharge Capacity (Ah)",
            "Discharge Capacity(mAh)",
            "Capacitance_DChg(mAh)",
            "DChg.Capacity(mAh)",
            "Discharge_Capacity",
            "Discharge_Capacity (Ah)",
            "DChg Capacity (Ah)",
            "DChg Capacity (AHr)",
            "Dischar. Cap.(Ah)",
            "Q discharge/mA.h",
        ),
    ),
    ColumnSpec(
        "charge_energy_wh",
        "charge_energy_wh",
        "Wh",
        False,
        "Energy accumulated during charge.",
        (
            "Charging Energy / Wh",
            "charging_energy_wh",
            "Charging Energy (Wh)",
            "Charge Energy",
            "Charge Energy(Wh)",
            "Charge Energy (Wh)",
            "Charge Energy(mWh)",
            "Engy_Chg(mWh)",
            "Charge_Energy",
            "Chg Energy (Wh)",
            "Chg Energy (WHr)",
        ),
    ),
    ColumnSpec(
        "discharge_energy_wh",
        "discharge_energy_wh",
        "Wh",
        False,
        "Energy accumulated during discharge.",
        (
            "Discharging Energy / Wh",
            "discharging_energy_wh",
            "Discharging Energy (Wh)",
            "Discharge Energy",
            "Discharge Energy(Wh)",
            "Discharge Energy (Wh)",
            "Discharge Energy(mWh)",
            "Engy_DChg(mWh)",
            "Discharge_Energy",
            "DChg Energy (Wh)",
            "DChg Energy (WHr)",
        ),
    ),
    ColumnSpec(
        "power_w",
        "power_w",
        "W",
        False,
        "Instantaneous power.",
        (
            "Power / W",
            "power_watt",
            "Power",
            "Power(W)",
            "Power (W)",
            "Power(mW)",
            "Power [W]",
            "P/W",
            "P(W)",
        ),
    ),
    ColumnSpec(
        "internal_resistance_ohm",
        "internal_resistance_ohm",
        "ohm",
        False,
        "Internal resistance.",
        (
            "Internal Resistance / ohm",
            "Internal Resistance",
            # Arbin's DC internal-resistance column; listed before its AC resistance (ACR), which a file can carry
            # empty beside it, so an Arbin export read by the generic adapter maps the measured column
            "Internal Resistance (Ohm)",
            "Internal Resistance (mΩ)",
            "Internal_Resistance",
            "DCIR(O)",
            "DCIR(Ω)",
            "DCIR/Ohms",
            "ACR (Ohm)",
            "ACImp/Ohms",
            "R/Ohm",
            "Rapp/Ohm",
            "IR",
            "AC_Impedance",
        ),
    ),
)

REQUIRED_COLUMNS = tuple(c.label for c in CANONICAL_COLUMNS if c.required)
# Few testers record these: a file without them is not incomplete.
_TESTER_STEP_FACTS = {"loop_index", "step_label", "step_end"}
OPTIONAL_COLUMNS = tuple(
    c.label for c in CANONICAL_COLUMNS if not c.required and c.label not in _TESTER_STEP_FACTS
)
ALL_COLUMNS = tuple(c.label for c in CANONICAL_COLUMNS)
LABEL_TO_SPEC = {c.label: c for c in CANONICAL_COLUMNS}
MACHINE_TO_LABEL = {c.machine_name: c.label for c in CANONICAL_COLUMNS}
ALIAS_TO_LABEL = {
    str(alias).strip().lower(): c.label
    for c in CANONICAL_COLUMNS
    for alias in (c.label, c.machine_name, *c.aliases)
}


def schema_dict() -> dict:
    return {
        "schema_version": BDS_SCHEMA_VERSION,
        "legacy_schema_versions": list(LEGACY_SCHEMA_VERSIONS),
        "required": list(REQUIRED_COLUMNS),
        "columns": [asdict(c) for c in CANONICAL_COLUMNS],
    }


def aliases_for(label: str, extra: Iterable[str] = ()) -> tuple[str, ...]:
    spec = LABEL_TO_SPEC[label]
    return (spec.label, spec.machine_name, *spec.aliases, *tuple(extra))


def canonical_label_for(label: str) -> str | None:
    """Return the BDS canonical field name for a canonical field or legacy alias."""
    return ALIAS_TO_LABEL.get(str(label).strip().lower())


# A header made of a quantity symbol, an optional qualifier and a base unit, joined by underscores, as exported by
# scripts and models: t_s, I_A, V_V, U_V, T_degC, and with a qualifier I_exp_A, V_meas_V. The unit decides between
# t (time) and T (temperature). Only base units, so no value needs scaling.
_SYMBOL_HEADER = re.compile(
    r"^(?P<symbol>t|time|i|u|v|T|temp)(?:_(?P<qualifier>[A-Za-z]+))?_(?P<unit>s|A|V|degC)$", re.IGNORECASE
)
_SYMBOL_LABELS = {
    ("t", "s"): "test_time_s",
    ("time", "s"): "test_time_s",
    ("i", "a"): "current_a",
    ("u", "v"): "voltage_v",
    ("v", "v"): "voltage_v",
    ("t", "degc"): "temperature_t1_deg_c",
    ("temp", "degc"): "temperature_t1_deg_c",
}
# qualifiers that say a column holds measured values; any other (sim, model, fit, pred, est, ref, ...) is not read
_MEASURED_QUALIFIERS = {"exp", "meas", "measured", "raw", "cell", "test"}


def symbol_label(header: str) -> str | None:
    """The canonical column a symbol header holds (``t_s``, ``I_exp_A``, ``T_degC``), or None: also None for a
    qualifier that does not say measured (``V_sim_V``, ``I_model_A``), whose values a model computed."""
    match = _SYMBOL_HEADER.match(str(header).strip())
    if match is None:
        return None
    qualifier = match.group("qualifier")
    if qualifier is not None and qualifier.lower() not in _MEASURED_QUALIFIERS:
        return None
    return _SYMBOL_LABELS.get((match.group("symbol").lower(), match.group("unit").lower()))


def symbol_unit(header: str) -> str | None:
    """The unit a symbol header states (``s`` for ``t_s``, ``degC`` for ``T_exp_degC``), or None."""
    match = _SYMBOL_HEADER.match(str(header).strip())
    return match.group("unit") if match is not None and symbol_label(header) is not None else None
