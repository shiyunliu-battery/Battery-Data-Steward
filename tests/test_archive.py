"""Batch conversion of archive members."""

import io
import tarfile
import zipfile

from openpyxl import Workbook

import bds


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
