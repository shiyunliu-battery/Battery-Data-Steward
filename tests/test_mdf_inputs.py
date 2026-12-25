from __future__ import annotations

import json

import numpy as np
import pytest

import bds

asammdf = pytest.importorskip("asammdf")


def _write(path, voltage_clock, current_clock, duplicate=False):
    with asammdf.MDF(version="4.10") as mdf:
        mdf.append([asammdf.Signal(np.array([3.2, 3.3]), voltage_clock, name="U", unit="V")])
        mdf.append([asammdf.Signal(np.array([-0.2, 0.25]), current_clock, name="I", unit="A")])
        if duplicate:
            mdf.append([asammdf.Signal(np.array([1.0, 2.0]), current_clock, name="I", unit="A")])
        mdf.save(path)
    return path


def test_mdf_reads_selected_channels_on_the_original_timebase(tmp_path):
    timestamps = np.array([-0.125, 0.875])
    path = _write(tmp_path / "cycler.mf4", timestamps, timestamps)
    profile = {"mdf_channels": {"voltage_v": "U", "current_a": "I"}}
    assert bds.detect_kind(path).evidence == {"mdf_version": "4.10"}
    assert bds.detect(path).cycler == "generic"

    data, report = bds.read_with_report(path, profile=profile, current_sign="preserve")
    assert report.validation.valid
    assert data.select("test_time_s", "voltage_v", "current_a").rows() == [
        (-0.125, 3.2, -0.2),
        (0.875, 3.3, 0.25),
    ]
    output = tmp_path / "normalized.csv"
    bds.convert(path, output, profile=profile, current_sign="preserve")
    receipt = json.loads(output.with_suffix(".csv.conversion-report.json").read_text())
    evidence = receipt["metadata"]["source_context"]["mdf"]
    assert evidence["channels"]["voltage_v"] == {
        "name": "U",
        "group": 0,
        "index": 1,
        "unit": "V",
        "time_master": "time",
        "invalid_samples": 0,
    }
    assert evidence["channels"]["current_a"]["group"] == 1
    assert evidence["mdf_version"] == "4.10"


def test_mdf_requires_an_explicit_channel_selection(tmp_path):
    clock = np.array([0.0, 1.0])
    path = _write(tmp_path / "cycler.mf4", clock, clock)
    with pytest.raises(bds.ConversionError, match="requires a profile with mdf_channels"):
        bds.read(path)


def test_mdf_requires_channel_addresses_when_names_repeat(tmp_path):
    clock = np.array([0.0, 1.0])
    path = _write(tmp_path / "duplicate.mf4", clock, clock, duplicate=True)
    profile = {"mdf_channels": {"voltage_v": "U", "current_a": "I"}}
    with pytest.raises(bds.ConversionError, match="Declare its group and index"):
        bds.read(path, profile=profile)

    profile = {"mdf_channels": {"voltage_v": "U", "current_a": {"name": "I", "group": 2, "index": 1}}}
    assert bds.read(path, profile=profile)["current_a"].to_list() == [1.0, 2.0]


def test_mdf_refuses_to_combine_different_native_clocks(tmp_path):
    path = _write(tmp_path / "unequal.mf4", np.array([0.0, 1.0]), np.array([0.0, 2.0]))
    profile = {"mdf_channels": {"voltage_v": "U", "current_a": "I"}}
    with pytest.raises(bds.ConversionError, match="clocks differ"):
        bds.read(path, profile=profile)


def test_mdf_keeps_source_invalid_records_on_the_original_clock(tmp_path):
    path = tmp_path / "flagged.mf4"
    clock = np.array([0.0, 1.0, 2.0])
    with asammdf.MDF(version="4.10") as mdf:
        mdf.append(
            [
                asammdf.Signal(
                    np.array([3.2, 1.0, 3.3]),
                    clock,
                    name="U",
                    unit="V",
                    invalidation_bits=np.array([False, True, False]),
                ),
                asammdf.Signal(np.array([-0.2, -0.2, 0.25]), clock, name="I", unit="A"),
            ]
        )
        mdf.save(path)
    profile = {"mdf_channels": {"voltage_v": "U", "current_a": "I"}}

    data, report = bds.read_with_report(path, profile=profile, strict=False, keep_raw=True)

    assert data["test_time_s"].to_list() == [0.0, 1.0, 2.0]
    assert data["voltage_v"].to_list() == [3.2, None, 3.3]
    assert data["raw:MDF voltage_v recorded"].to_list() == [3.2, 1.0, 3.3]
    assert data["raw:MDF voltage_v invalid"].to_list() == [False, True, False]
    assert not report.validation.valid
    assert report.metadata["source_context"]["mdf"]["channels"]["voltage_v"]["invalid_samples"] == 1
    with pytest.raises(bds.ValidationFailed):
        bds.read(path, cycler="generic", profile=profile)


def _write_esd(path, chamber=True):
    """A recording as Keysight ESD writes it: one group per channel, and a record that holds only a time."""
    clock = np.array([0.5, 1.0, 1.5])
    invalid = np.array([False, True, False])
    channels = [("U", "V", [3.2, 0.0, 3.3]), ("I", "A", [41.7, 0.0, 41.6]), ("Qpos", "Ah", [0.0, 0.0, 20.8])]
    if chamber:
        channels.append(("ClimaTemp", "°C", [25.0, 0.0, 25.1]))
    with asammdf.MDF(version="4.10") as mdf:
        for name, unit, samples in channels:
            signal = asammdf.Signal(np.array(samples), clock, name=name, unit=unit, invalidation_bits=invalid)
            mdf.append([signal])
        mdf.save(path)
    content = bytearray(path.read_bytes())
    content[16:24] = b"ESD     "
    path.write_bytes(content)
    return path


def test_keysight_esd_recording_is_read_without_a_profile(tmp_path):  # bdc_000078
    path = _write_esd(tmp_path / "esd.mf4")
    assert (bds.detect(path).cycler, bds.detect_kind(path).kind) == ("scienlab", "timeseries")

    data, report = bds.read_with_report(path)

    assert report.validation.valid
    columns = ["test_time_s", "voltage_v", "current_a", "ambient_temperature_deg_c"]
    assert data.select(columns).rows() == [(0.5, 3.2, 41.7, 25.0), (1.5, 3.3, 41.6, 25.1)]
    assert "step_time_s" not in {item.column for item in report.provenance}
    context = report.metadata["source_context"]
    assert context["clock_only_rows"] == [{"time_s": 1.0}]
    assert (context["mdf"]["program"], context["mdf"]["channels_not_read"]) == ("ESD", ["Qpos"])


def test_keysight_esd_recording_needs_no_chamber_sensor(tmp_path):
    data = bds.read(_write_esd(tmp_path / "esd.mf4", chamber=False))
    assert data["voltage_v"].to_list() == [3.2, 3.3] and "ambient_temperature_deg_c" not in data.columns
