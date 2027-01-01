"""Archive members that lead to the same extracted path keep their own data."""

import io
import tarfile
import zipfile

import pytest
from openpyxl import Workbook

import bds
from battery_data_steward.archive import batch_sources


def _csv(voltage):
    return f"Test Time (s),Voltage (V),Current (A)\n0,{voltage},0.1\n1,{voltage},0.1\n".encode()


def _archive(kind, members):
    """An archive of `members`, a list of (name, data) pairs, as bytes."""
    buffer = io.BytesIO()
    if kind == "zip":
        with zipfile.ZipFile(buffer, "w") as archive:
            for name, data in members:
                archive.writestr(name, data)
    else:
        with tarfile.open(fileobj=buffer, mode="w") as archive:
            for name, data in members:
                info = tarfile.TarInfo(name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _converted_voltages(records, tmp_path):
    """The voltage each record was converted from, by the output hash it reports.

    The hash is that of the data written for the record, whatever the output file is named.
    """
    voltages = {}
    for voltage in (3.1, 3.2):
        raw = tmp_path / f"reference-{voltage}.csv"
        raw.write_bytes(_csv(voltage))
        report = bds.convert(raw, raw.with_suffix(".bds.csv"), cycler="generic")
        voltages[report.metadata["output_sha256"]] = voltage
    assert len(voltages) == 2
    assert [record["status"] for record in records] == ["ok"] * len(records)
    return [voltages[record["metadata"]["output_sha256"]] for record in records]


def _extracted(path):
    """(archive member, path below the folder of the archive, text) of each source in an archive."""
    with batch_sources(path, supported_suffixes={".csv"}) as sources:
        root = f"/{path.stem}/"
        return [
            (source.archive_member, source.path.as_posix().split(root, 1)[1], source.path.read_text())
            for source in sources
        ]


@pytest.mark.parametrize("kind", ["zip", "tar"])
@pytest.mark.parametrize(
    "names",
    [
        ("a:b.csv", "a?b.csv"),
        ("a:b/c.csv", "a?b/c.csv"),
        ("../c.csv", "c.csv"),
        # The same file on Windows and macOS.
        ("Cell1.csv", "cell1.csv"),
    ],
)
def test_members_with_the_same_extracted_path_keep_their_own_data(tmp_path, kind, names):
    archive = tmp_path / f"records.{kind}"
    archive.write_bytes(_archive(kind, [(names[0], _csv(3.1)), (names[1], _csv(3.2))]))

    records = bds.batch_convert(archive, tmp_path / "out", cycler="generic")

    assert [record["archive_member"] for record in records] == list(names)
    assert _converted_voltages(records, tmp_path) == [3.1, 3.2]


@pytest.mark.parametrize("kind", ["zip", "tar"])
def test_nested_archive_beside_a_folder_of_its_name_keeps_its_own_data(tmp_path, kind):
    nested = _archive("zip", [("c.csv", _csv(3.2))])
    archive = tmp_path / f"records.{kind}"
    archive.write_bytes(_archive(kind, [("x/c.csv", _csv(3.1)), ("x.zip", nested)]))

    records = bds.batch_convert(archive, tmp_path / "out", cycler="generic")

    assert [record["archive_member"] for record in records] == ["x/c.csv", "c.csv"]
    assert _converted_voltages(records, tmp_path) == [3.1, 3.2]


def test_nested_archives_and_a_file_of_the_same_name_are_all_read(tmp_path):
    archive = tmp_path / "records.zip"
    archive.write_bytes(
        _archive(
            "zip",
            [
                ("x", b"a file where the folder of x.zip would be"),
                ("x.zip", _archive("zip", [("c.csv", _csv(3.1))])),
                ("x.tar", _archive("tar", [("c.csv", _csv(3.2))])),
            ],
        )
    )

    records = bds.batch_convert(archive, tmp_path / "out", cycler="generic")

    assert _converted_voltages(records, tmp_path) == [3.1, 3.2]


def test_archives_in_a_folder_with_similar_names_keep_their_own_data(tmp_path):
    folder = tmp_path / "input"
    folder.mkdir()
    (folder / "a#b.zip").write_bytes(_archive("zip", [("c.csv", _csv(3.1))]))
    (folder / "a+b.zip").write_bytes(_archive("zip", [("c.csv", _csv(3.2))]))

    records = bds.batch_convert(folder, tmp_path / "out", cycler="generic")

    assert _converted_voltages(records, tmp_path) == [3.1, 3.2]


@pytest.mark.parametrize(
    "members",
    [
        # The parts of a NEWARE export are found by the name of the first one.
        ["a+b.csv", "a+b_1.csv", "a#b.csv", "a#b_1.csv"],
        # An impedance file finds `frequencies.csv` in its own folder, whatever its own name is.
        ["a+b/eis1.csv", "a+b/frequencies.csv", "a#b/eis2.csv", "a#b/frequencies.csv"],
        ["Cell/eis1.csv", "Cell/frequencies.csv", "cell/eis2.csv", "cell/frequencies.csv"],
    ],
)
def test_colliding_members_keep_their_name_and_their_siblings(tmp_path, members):
    archive = tmp_path / "records.zip"
    archive.write_bytes(_archive("zip", [(name, name.encode()) for name in members]))

    extracted = _extracted(archive)

    assert [(member, text) for member, _, text in extracted] == [(name, name) for name in members]
    folders = [path.rpartition("/")[0] for _, path, _ in extracted]
    assert folders[0] == folders[1] != folders[2] == folders[3]
    names = [path.rpartition("/")[2] for _, path, _ in extracted]
    assert names == [name.rpartition("/")[2].replace("+", "_").replace("#", "_") for name in members]


def test_a_nested_archive_does_not_share_the_folder_of_its_name(tmp_path):
    nested = _archive("zip", [("cell_1.csv", b"")])
    archive = tmp_path / "records.zip"
    archive.write_bytes(_archive("zip", [("x/cell.csv", b""), ("x.zip", nested)]))

    first, second = (path.rpartition("/")[0] for _, path, _ in _extracted(archive))

    assert first != second


@pytest.mark.parametrize("kind", ["zip", "tar"])
def test_members_that_do_not_collide_keep_their_path(tmp_path, kind):
    nested = _archive("zip", [("c.csv", b"")])
    members = ["x/y/c.csv", "x/c.csv", "x/y/c_1.csv", "./c.csv", "a+b/c.csv", "z.zip"]
    archive = tmp_path / f"records.{kind}"
    archive.write_bytes(_archive(kind, [(name, nested if name == "z.zip" else b"") for name in members]))

    assert [path for _, path, _ in _extracted(archive)] == [
        "x/y/c.csv",
        "x/c.csv",
        "x/y/c_1.csv",
        "c.csv",
        "a_b/c.csv",
        "z/c.csv",
    ]


def test_a_tar_file_that_ends_with_a_zip_file_is_read_as_tar(tmp_path):
    # An .xlsx file is a zip file too, and `zipfile.is_zipfile` finds it at the end of the tar file.
    workbook = Workbook()
    for row in (["Test Time (s)", "Voltage (V)", "Current (A)"], [0, 3.2, 0.1], [1, 3.2, 0.1]):
        workbook.active.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    archive = tmp_path / "records.tar"
    archive.write_bytes(_archive("tar", [("a.csv", _csv(3.1)), ("b.xlsx", buffer.getvalue())]))

    records = bds.batch_convert(archive, tmp_path / "out", cycler="generic")

    assert [(record["status"], record["archive_member"]) for record in records] == [
        ("ok", "a.csv"),
        ("ok", "b.xlsx"),
    ]


@pytest.mark.parametrize("kind", ["zip", "tar"])
@pytest.mark.parametrize("later_name", ["c.csv", "./c.csv"])
@pytest.mark.filterwarnings("ignore:Duplicate name:UserWarning")
def test_a_later_entry_of_the_same_member_replaces_the_earlier_one(tmp_path, kind, later_name):
    archive = tmp_path / f"records.{kind}"
    archive.write_bytes(_archive(kind, [("c.csv", _csv(3.1)), ("d.csv", _csv(3.1)), (later_name, _csv(3.2))]))

    records = bds.batch_convert(archive, tmp_path / "out", cycler="generic")

    assert [record["archive_member"] for record in records] == [later_name, "d.csv"]
    assert _converted_voltages(records, tmp_path) == [3.2, 3.1]
