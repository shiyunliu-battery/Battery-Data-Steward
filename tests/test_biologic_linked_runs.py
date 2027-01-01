from datetime import datetime, timedelta
from pathlib import Path

import polars as pl
import pytest

import bds

FIXTURES = Path(__file__).parent / "fixtures" / "biologic" / "linked"


@pytest.mark.parametrize(
    ("folder", "version", "count", "gap"),
    [("v10_40", "10.40", 2, 0.0006), ("v11_36", "11.36", 5, 0.0012)],
)
def test_linked_run_preserves_native_times_and_sources(folder, version, count, gap):
    root = FIXTURES / folder
    settings = next(root.glob("*.mps"), None)
    parts = sorted(root.glob("*.mpt"))
    groups = bds.group_biologic_files(root)
    assert len(groups) == 1
    assert groups[0]["settings_path"] == (str(settings) if settings else None)
    assert [s["software_version"] for s in groups[0]["segments"]] == [version] * count
    combined, report = bds.read_biologic_run(settings or list(reversed(parts)))
    per_source = [bds.read(path, cycler="biologic") for path in parts]
    assert report.validation.valid and report.rows == combined.height == 4 * count
    assert combined["test_time_s"].equals(pl.concat([part["test_time_s"] for part in per_source]))
    assert combined["source_record_index"].to_list() == [1, 2, 3, 4] * count
    assert combined["source_technique_index"].unique().sort().to_list() == list(range(1, count + 1))
    assert combined["source_file"].unique(maintain_order=True).to_list() == [str(part) for part in parts]
    proof = report.to_dict()["metadata"]["biologic_run"]
    assert proof["boundaries"][0]["elapsed_gap_s"] == pytest.approx(gap, abs=1e-9)
    assert all(len(s["sha256"]) == 64 for s in proof["sources"])
    assert proof["sources"][-1]["output_last_row"] == 4 * count
    if folder == "v11_36":
        assert combined["source_cycle_index"].equals(pl.concat([part["cycle_index"] for part in per_source]))
        assert (
            combined.group_by("cycle_index")
            .agg(pl.col("source_technique_index").n_unique())["source_technique_index"]
            .max()
            == 1
        )


def test_linked_loop_and_spectra_are_discovered_without_flattening():
    root = FIXTURES / "v11_36_loop"
    groups = bds.group_biologic_files(root)
    assert len(groups) == 1
    assert groups[0]["planned_techniques"][7] == "Loop"
    assert [s["data_kind"] for s in groups[0]["segments"]] == ["timeseries", "eis"]
    assert not groups[0]["can_check_for_stitching"]
    with pytest.raises(bds.ConversionError, match="separate EIS measurement stream"):
        bds.read_biologic_run(root)


def test_missing_technique_cannot_be_silently_skipped():
    files = sorted((FIXTURES / "v11_36").glob("*.mpt"))
    with pytest.raises(bds.ConversionError, match="missing or repeated"):
        bds.read_biologic_run([*files[:1], *files[2:]])


def test_absolute_export_uses_recorded_start_and_keeps_time_of_day(tmp_path):
    # Express authentic observations using the alternative clock representation
    # in the EC-Lab manual. The second technique starts well after acquisition.
    source = sorted((FIXTURES / "v10_40").glob("*.mpt"))[1]
    lines = source.read_text(encoding="cp1252").splitlines()
    count = int(lines[1].split(":")[1])
    index = lines[count - 1].split("\t").index("time/s")
    start = datetime(2018, 6, 8, 9, 58, 48)
    for i, row in enumerate(lines[count:], start=count):
        cells = row.split("\t")
        absolute = start + timedelta(seconds=float(cells[index]))
        cells[index] = absolute.strftime("%m/%d/%Y %H:%M:%S.%f")
        lines[i] = "\t".join(cells)
    path = tmp_path / source.name
    path.write_text("\n".join(lines) + "\n", encoding="cp1252")
    output, report = bds.read_with_report(path, cycler="biologic")
    assert output["test_time_s"].to_list() == pytest.approx(
        bds.read(source)["test_time_s"].to_list(), abs=1e-6
    )
    assert report.metadata["biologic_elapsed_time_derived_from_absolute"]
    assert output["date_time"][0].startswith("2018-06-08T10:07:57.781")


def test_bt_lab_channel_bank_and_settings_are_recognized():
    pytest.importorskip("galvani")
    settings = next((FIXTURES / "bt_lab").glob("*.mps"))
    (group,) = bds.group_biologic_files(settings)
    assert group["channel"] == 1
    assert group["channel_bank"] == "A"
    assert group["planned_techniques"][3] == "Loop"
    (segment,) = group["segments"]
    assert segment["data_kind"] == "eis"
    assert segment["technique_index"] == 1
    assert not group["can_check_for_stitching"]


def test_native_peis_v11_preserves_the_measured_spectrum():
    pytest.importorskip("galvani")
    root = FIXTURES.parent / "peis_v11"
    expected = pl.read_csv(root / "expected.csv")

    spectrum = bds.read_eis(root / "peis-measured.mpr")

    assert spectrum.height == 54
    assert spectrum.select(expected.columns).equals(expected)
    assert spectrum["Zim_exp_Ohm"].equals(-expected["-Zim_exp_Ohm"])
    assert bds.validate_eis(spectrum).valid


def test_native_peis_v11_without_measurements_reports_an_empty_acquisition():
    pytest.importorskip("galvani")
    with pytest.raises(bds.UnsupportedFormatError, match="no recorded measurements"):
        bds.read_eis(FIXTURES.parent / "peis_v11" / "peis-empty.mpr")


def test_bt_lab_text_export_saved_as_txt_reads_like_mpt():
    # BT-Lab writes its ASCII export with an absolute clock in time/s; this one was saved with a .txt name
    path = FIXTURES.parent / "bt-lab-ascii-excerpt.txt"
    assert bds.detect_kind(path).kind == "timeseries"
    output, report = bds.read_with_report(path)
    assert report.cycler == "biologic" and output.height == 55
    # The report names the columns of the file (bdc_000100): every source of a mapping is one of them.
    columns = report.metadata["raw_columns"]
    assert "time/s" in columns and not {"Absolute Time", "test_time_s"} & {
        *columns,
        *report.metadata["mapped_columns"],
    }
    assert {
        p.source for p in report.provenance if p.column in {"test_time_s", "voltage_v", "current_a"}
    } <= set(columns)
    assert report.metadata["biologic_elapsed_time_derived_from_absolute"]
    assert output["test_time_s"][0] == 0 and output["test_time_s"].is_sorted()
    assert output["current_a"].max() == pytest.approx(3.3960461)  # 3.3960461E+003 mA


def test_bt_lab_start_set_by_the_software_is_the_clock_origin(tmp_path):
    # BT-Lab writes this header when it lost the acquisition date; the records keep absolute times
    path = tmp_path / "cell2_test109.txt"
    path.write_bytes(
        b"BT-Lab ASCII FILE\r\nNb header lines : 4    \r\n"
        b"Acquisition started on : Date Not Found - Start set to 04/07/2022 11:51:05.46   \r\n"
        b"time/s\tEcell/V\tI/mA\t\t\r\n"
        b"04/07/2022 11:51:05.46\t3.6422460E+000\t0.0000000E+000\t0\r\n"
        b"04/07/2022 11:52:05.46\t3.6422460E+000\t-1.0000000E+003\t0\r\n"
    )
    output, report = bds.read_with_report(path)
    assert report.cycler == "biologic"
    assert output["test_time_s"].to_list() == [0.0, 60.0]
    assert report.metadata["biologic_acquisition_start_set_by_software"].startswith("Date Not Found")
