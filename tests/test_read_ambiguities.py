"""How BDS settles, or reports, what a file leaves open: the day/month order of slash-separated dates, which of
several cycle counters is the cycle number, and which temperature column is the cell and which the chamber."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

import battery_data_steward as bds


def _issues(report, code):
    return [issue for issue in report.validation.issues if issue.code == code]


def _utc(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC).timestamp()


def _write(tmp_path, text, name="cell.csv"):
    path = tmp_path / name
    path.write_text(text)
    return path


# ------------------------------------------------------------------------------------------------ date order


def test_a_day_above_twelve_settles_day_first(tmp_path):
    source = _write(
        tmp_path,
        "DateTime,Voltage,Current\n12/02/2023 10:00:00,4,1\n13/02/2023 10:00:00,4,1\n",
    )
    frame, report = bds.read_with_report(source, cycler="generic")
    assert frame["unix_time_s"].to_list() == [_utc("2023-02-12 10:00:00"), _utc("2023-02-13 10:00:00")]
    (issue,) = _issues(report, "date-order-inferred")
    assert issue.level == "info"
    assert issue.details["order"] == "dayfirst"
    assert issue.details["example"] == "13/02/2023"
    assert report.metadata["date_order"] == {
        "order": "dayfirst",
        "source": "inferred",
        "column": "DateTime",
        "basis": "value above 12",
    }
    assert not any("month-first" in warning for warning in report.warnings)
    assert "reading_issues" not in report.metadata


def test_a_month_field_above_twelve_settles_month_first(tmp_path):
    source = _write(
        tmp_path,
        "DateTime,Voltage,Current\n02/12/2023 10:00:00,4,1\n02/13/2023 10:00:00,4,1\n",
    )
    frame, report = bds.read_with_report(source, cycler="generic")
    assert frame["unix_time_s"].to_list() == [_utc("2023-02-12 10:00:00"), _utc("2023-02-13 10:00:00")]
    (issue,) = _issues(report, "date-order-inferred")
    assert issue.details["order"] == "monthfirst"


def test_elapsed_time_settles_dates_with_no_field_above_twelve(tmp_path):
    # Midnight passes between the second and third records: 06/02 -> 07/02 is one day if day first, a month if
    # month first. The elapsed time says 60 s passed, so only day first fits.
    source = _write(
        tmp_path,
        "DateTime,Test Time (s),Voltage,Current\n"
        "06/02/2019 23:59:00,0,4,1\n"
        "06/02/2019 23:59:30,30,4,1\n"
        "07/02/2019 00:00:00,60,4,1\n"
        "07/02/2019 00:00:30,90,4,1\n",
    )
    frame, report = bds.read_with_report(source, cycler="generic")
    assert frame["unix_time_s"][0] == _utc("2019-02-06 23:59:00")
    (issue,) = _issues(report, "date-order-inferred")
    assert issue.details["order"] == "dayfirst"
    assert issue.details["basis"] == "agreement with the elapsed time"
    assert issue.details["date_changes"] == 1
    assert issue.details["median_difference_s"]["dayfirst"] == 0
    assert report.metadata["date_order"]["basis"] == "elapsed time"
    assert not any("month-first" in warning for warning in report.warnings)


def test_elapsed_time_can_also_settle_month_first(tmp_path):
    source = _write(
        tmp_path,
        "DateTime,Test Time (s),Voltage,Current\n02/06/2019 23:59:30,0,4,1\n02/07/2019 00:00:30,60,4,1\n",
    )
    frame, report = bds.read_with_report(source, cycler="generic")
    assert frame["unix_time_s"][0] == _utc("2019-02-06 23:59:30")
    assert _issues(report, "date-order-inferred")[0].details["order"] == "monthfirst"


def test_dates_on_one_day_stay_ambiguous_and_are_read_month_first(tmp_path):
    source = _write(
        tmp_path,
        "DateTime,Test Time (s),Voltage,Current\n06/02/2019 10:00:00,0,4,1\n06/02/2019 10:00:30,30,4,1\n",
    )
    frame, report = bds.read_with_report(source, cycler="generic")
    assert frame["unix_time_s"][0] == _utc("2019-06-02 10:00:00")
    (issue,) = _issues(report, "date-order-ambiguous")
    assert issue.level == "warning"
    assert issue.details["assumed"] == "monthfirst"
    assert issue.details["reason"] == "the date never changes within the file"
    assert any("month-first" in warning for warning in report.warnings)
    assert report.metadata["date_order"]["source"] == "ambiguous"


def test_elapsed_time_that_fits_neither_reading_leaves_the_order_open(tmp_path):
    # The elapsed clock jumps by a week where the date changes: neither reading agrees with it.
    source = _write(
        tmp_path,
        "DateTime,Test Time (s),Voltage,Current\n06/02/2019 23:59:30,0,4,1\n07/02/2019 00:00:30,604800,4,1\n",
    )
    _, report = bds.read_with_report(source, cycler="generic")
    (issue,) = _issues(report, "date-order-ambiguous")
    assert issue.details["reason"] == "the elapsed time does not tell the two readings apart"
    assert set(issue.details["median_difference_s"]) == {"dayfirst", "monthfirst"}


def test_dates_that_fit_no_single_order_are_flagged(tmp_path):
    source = _write(
        tmp_path,
        "DateTime,Voltage,Current\n13/01/2023 10:00:00,4,1\n01/14/2023 10:00:00,4,1\n",
    )
    _, report = bds.read_with_report(source, cycler="generic")
    (issue,) = _issues(report, "date-order-inconsistent")
    assert issue.level == "warning"
    assert issue.details["day_first_example"] == "13/01/2023"
    assert issue.details["month_first_example"] == "01/14/2023"


def test_dates_whose_day_equals_their_month_need_no_order(tmp_path):
    source = _write(
        tmp_path,
        "DateTime,Voltage,Current\n05/05/2023 10:00:00,4,1\n05/05/2023 10:00:30,4,1\n",
    )
    _, report = bds.read_with_report(source, cycler="generic")
    assert not [issue for issue in report.validation.issues if issue.code.startswith("date-order")]
    assert "date_order" not in report.metadata
    assert not any("month-first" in warning for warning in report.warnings)


def test_a_declared_date_order_is_used_without_checking(tmp_path):
    source = _write(
        tmp_path,
        "DateTime,Voltage,Current\n06/02/2019 10:00:00,4,1\n06/02/2019 10:00:30,4,1\n",
    )
    frame, report = bds.read_with_report(source, cycler="generic", profile={"date_order": "dayfirst"})
    assert frame["unix_time_s"][0] == _utc("2019-02-06 10:00:00")
    assert report.metadata["date_order"] == {"order": "dayfirst", "source": "profile"}
    assert not [issue for issue in report.validation.issues if issue.code.startswith("date-order")]


# ----------------------------------------------------------------------------------------------- cycle columns


def test_a_constant_cycle_column_beside_a_counting_one_is_a_warning(tmp_path):
    source = _write(
        tmp_path,
        "Test Time,Voltage,Current,Cycle,Cycle Number\n0,4,1,0,1\n1,4,1,0,1\n2,4,1,0,2\n3,4,1,0,3\n",
    )
    frame, report = bds.read_with_report(source, cycler="generic")
    assert frame["cycle_index"].to_list() == [0, 0, 0, 0]  # the choice is reported, not changed
    (issue,) = _issues(report, "cycle-column-constant")
    assert issue.level == "warning"
    assert issue.details["chosen"]["column"] == "Cycle"
    (alternative,) = issue.details["alternatives"]
    assert alternative == {
        "column": "Cycle Number",
        "distinct": 3,
        "min": 1,
        "max": 3,
        "non_decreasing": True,
    }
    assert any("Cycle Number" in warning for warning in report.warnings)


def test_maccor_cycle_c_is_read_before_cycle_p(tmp_path):
    source = _write(
        tmp_path,
        "Test Time,Voltage,Current,Cycle P,Cycle C\n0,4,1,0,1\n1,4,1,0,1\n2,4,1,0,2\n3,4,1,0,3\n",
    )
    frame, report = bds.read_with_report(source, cycler="maccor")
    assert frame["cycle_index"].to_list() == [1, 1, 2, 3]
    assert not _issues(report, "cycle-column-constant")
    (issue,) = _issues(report, "cycle-column-alternatives")
    assert issue.level == "info"
    assert issue.details["chosen"]["column"] == "Cycle C"
    assert [item["column"] for item in issue.details["alternatives"]] == ["Cycle P"]
    assert any(item.column == "cycle_index" and item.source == "Cycle C" for item in report.provenance)


def test_the_cycle_column_named_in_the_profile_is_used(tmp_path):
    source = _write(
        tmp_path,
        "Test Time,Voltage,Current,Cycle P,Cycle C\n0,4,1,0,1\n1,4,1,0,2\n",
    )
    frame, report = bds.read_with_report(
        source, cycler="maccor", profile={"columns": {"cycle_index": "Cycle P"}}
    )
    assert frame["cycle_index"].to_list() == [0, 0]
    assert not [issue for issue in report.validation.issues if issue.code.startswith("cycle-column")]


def test_other_differing_cycle_counters_are_recorded(tmp_path):
    source = _write(
        tmp_path,
        "Test Time,Voltage,Current,Cycle,Cycle Number\n0,4,1,1,10\n1,4,1,2,11\n",
    )
    _, report = bds.read_with_report(source, cycler="generic")
    (issue,) = _issues(report, "cycle-column-alternatives")
    assert issue.level == "info"
    assert issue.details["chosen"]["column"] == "Cycle"
    assert [item["column"] for item in issue.details["alternatives"]] == ["Cycle Number"]


def test_identical_or_non_counter_cycle_columns_are_not_reported(tmp_path):
    source = _write(
        tmp_path,
        "Test Time,Voltage,Current,Cycle,Cycle ID,Cycle Label\n0,4,1,1,1,a\n1,4,1,2,2,b\n",
    )
    _, report = bds.read_with_report(source, cycler="generic")
    assert not [issue for issue in report.validation.issues if issue.code.startswith("cycle-column")]


# ------------------------------------------------------------------------------------------ temperature roles


def test_temperature_roles_are_read_from_header_words(tmp_path):
    source = _write(
        tmp_path,
        "Test Time,Voltage,Current,Temperature Cell [degC],Temperature Chamber [degC]\n0,4,1,25.5,25.0\n1,4,1,26.0,25.0\n",
    )
    frame, report = bds.read_with_report(source, cycler="generic")
    assert frame["temperature_t1_deg_c"].to_list() == [25.5, 26.0]
    assert frame["ambient_temperature_deg_c"].to_list() == [25.0, 25.0]
    found = {
        issue.details["column"]: issue.details for issue in _issues(report, "temperature-role-from-header")
    }
    assert found["Temperature Cell [degC]"]["canonical"] == "temperature_t1_deg_c"
    assert found["Temperature Cell [degC]"]["word"] == "cell"
    assert found["Temperature Chamber [degC]"]["canonical"] == "ambient_temperature_deg_c"
    provenance = {item.column: item for item in report.provenance}
    assert provenance["temperature_t1_deg_c"].source == "Temperature Cell [degC]"
    assert "role from the header word 'cell'" in provenance["temperature_t1_deg_c"].transform
    assert "Temperature Cell [degC]" not in report.unmapped_columns


def test_a_kelvin_temperature_header_is_converted(tmp_path):
    source = _write(tmp_path, "Test Time,Voltage,Current,Chamber Temperature (K)\n0,4,1,298.15\n")
    frame, _ = bds.read_with_report(source, cycler="generic")
    assert frame["ambient_temperature_deg_c"].to_list() == [pytest.approx(25.0)]


def test_two_headers_for_one_temperature_role_map_neither(tmp_path):
    source = _write(
        tmp_path,
        "Test Time,Voltage,Current,Temperature Can [degC],Temperature Surface [degC]\n0,4,1,25,26\n",
    )
    frame, report = bds.read_with_report(source, cycler="generic")
    assert "temperature_t1_deg_c" not in frame.columns
    (issue,) = _issues(report, "temperature-role-ambiguous")
    assert issue.level == "warning"
    assert issue.details["columns"] == ["Temperature Can [degC]", "Temperature Surface [degC]"]


def test_header_words_do_not_override_a_mapped_temperature(tmp_path):
    source = _write(
        tmp_path,
        "Test Time,Voltage,Current,Temperature,Temperature Chamber [degC]\n0,4,1,20,25\n",
    )
    frame, report = bds.read_with_report(source, cycler="generic")
    assert frame["ambient_temperature_deg_c"].to_list() == [20]
    assert not _issues(report, "temperature-role-from-header")


@pytest.mark.parametrize(
    "header",
    [
        "Temperature Cell Rate [degC/min]",
        "Cell Voltage [V]",
        "Temperature Gradient [V]",
        "Temp Sensor 3 [degC]",
    ],
)
def test_headers_without_a_role_or_with_another_unit_are_left_alone(header, tmp_path):
    source = _write(tmp_path, f"Test Time,Voltage,Current,{header}\n0,4,1,1\n")
    frame, report = bds.read_with_report(source, cycler="generic")
    assert "temperature_t1_deg_c" not in frame.columns
    assert "ambient_temperature_deg_c" not in frame.columns
    assert not [issue for issue in report.validation.issues if issue.code.startswith("temperature-role")]


def test_maccor_text_export_reads_thousands_grouped_record_numbers():
    # Maccor writes Rec as 1,000 from the thousandth record while every measured value has a dot decimal
    source = Path(__file__).parent / "fixtures" / "maccor" / "text-export-thousands-excerpt.txt"
    frame, report = bds.read_with_report(source)
    assert report.cycler == "maccor" and report.validation.valid
    assert report.metadata["decimal_separator_inferred"] == "."
    assert frame["record_index"].to_list()[-3:] == [1024, 1025, 1026]
    assert frame["current_a"][-1] == pytest.approx(-0.55)  # MD = D
