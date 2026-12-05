"""Tests for CSV, XLSX, XLS, and TXT recipient parsing, validation, and temp cleanup."""

import io
import os
import tempfile
from unittest.mock import patch
import openpyxl
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from mailer.services.file_upload import (
    XLS_MAGIC,
    FileValidationError,
    process_uploaded_file,
)


def _make_xlsx_bytes(rows: list[list[object]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_parse_valid_csv_deduplicates_and_filters_invalid_and_suppressed():
    csv_bytes = (
        "Name,Email\n"
        "Srinivas,srinivas@gmail.com\n"
        "Rahul,rahul@gmail.com\n"
        "Duplicate Srinivas,SRINIVAS@gmail.com\n"
        "Bad Email,not-an-email\n"
        ",missingname@gmail.com\n"
        "Opted Out,unsub@gmail.com\n"
    ).encode("utf-8")
    uploaded = SimpleUploadedFile("recipients.csv", csv_bytes, content_type="text/csv")

    result = process_uploaded_file(uploaded, suppressed_emails={"unsub@gmail.com"})

    assert result.file_format == "csv"
    assert result.valid_count == 2
    assert result.duplicate_count == 1
    assert result.invalid_count == 2
    assert result.suppressed_count == 1
    assert [(r.name, r.email) for r in result.recipients] == [
        ("Srinivas", "srinivas@gmail.com"),
        ("Rahul", "rahul@gmail.com"),
    ]


def test_parse_valid_xlsx():
    xlsx_bytes = _make_xlsx_bytes(
        [
            ["Name", "Email"],
            ["Srinivas", "srinivas@gmail.com"],
            ["Karthik", "karthik@gmail.com"],
        ]
    )
    uploaded = SimpleUploadedFile(
        "recipients.xlsx",
        xlsx_bytes,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

    result = process_uploaded_file(uploaded)

    assert result.file_format == "xlsx"
    assert result.valid_count == 2
    assert [(r.name, r.email) for r in result.recipients] == [
        ("Srinivas", "srinivas@gmail.com"),
        ("Karthik", "karthik@gmail.com"),
    ]


def test_parse_valid_txt_without_and_with_header():
    txt_no_header = (
        "Srinivas,srinivas@gmail.com\n"
        "Rahul,rahul@gmail.com\n"
        "Karthik,karthik@gmail.com\n"
    ).encode("utf-8")
    uploaded = SimpleUploadedFile("recipients.txt", txt_no_header, content_type="text/plain")
    res1 = process_uploaded_file(uploaded)
    assert res1.file_format == "txt"
    assert res1.valid_count == 3

    txt_with_header = ("Name,Email\nSrinivas,srinivas@gmail.com\n").encode("utf-8")
    uploaded2 = SimpleUploadedFile("recipients_header.txt", txt_with_header, content_type="text/plain")
    res2 = process_uploaded_file(uploaded2)
    assert res2.valid_count == 1


def test_parse_valid_xls_via_xlrd():
    fake_xls = SimpleUploadedFile("legacy.xls", XLS_MAGIC + b"\x00" * 64)

    class FakeSheet:
        nrows = 3

        def row_values(self, idx):
            return [
                ["Name", "Email"],
                ["Srinivas", "srinivas@gmail.com"],
                ["Rahul", "rahul@gmail.com"],
            ][idx]

    class FakeWorkbook:
        nsheets = 1

        def sheet_by_index(self, idx):
            assert idx == 0
            return FakeSheet()

    with patch("mailer.services.excel_processor.xlrd.open_workbook", return_value=FakeWorkbook()):
        result = process_uploaded_file(fake_xls)

    assert result.file_format == "xls"
    assert result.valid_count == 2


@pytest.mark.parametrize(
    "filename,content",
    [
        ("extra.csv", b"Name,Email,Phone\nSrinivas,srinivas@gmail.com,12345\n"),
        ("wrong_header.csv", b"FullName,Mail\nSrinivas,srinivas@gmail.com\n"),
        ("extra.txt", b"Srinivas,srinivas@gmail.com,Extra\n"),
        ("bad_ext.json", b'[{"name":"a","email":"a@b.com"}]'),
        ("spoofed.xlsx", b"Name,Email\nSrinivas,srinivas@gmail.com\n"),
        ("empty.csv", b""),
    ],
)
def test_rejects_invalid_schema_spoofed_and_unsupported_files(filename, content):
    uploaded = SimpleUploadedFile(filename, content)
    with pytest.raises(FileValidationError):
        process_uploaded_file(uploaded)


def test_rejects_extra_columns_in_xlsx():
    xlsx_bytes = _make_xlsx_bytes(
        [
            ["Name", "Email", "Department"],
            ["Srinivas", "srinivas@gmail.com", "CSE"],
        ]
    )
    uploaded = SimpleUploadedFile("three_cols.xlsx", xlsx_bytes)
    with pytest.raises(FileValidationError):
        process_uploaded_file(uploaded)


def test_temporary_uploaded_file_is_deleted_after_processing(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    csv_bytes = b"Name,Email\nSrinivas,srinivas@gmail.com\n"
    uploaded = SimpleUploadedFile("cleanup.csv", csv_bytes)

    process_uploaded_file(uploaded)
    assert list(tmp_path.iterdir()) == []

    bad_uploaded = SimpleUploadedFile("bad.csv", b"Wrong,Header\nA,b@c.com\n")
    with pytest.raises(FileValidationError):
        process_uploaded_file(bad_uploaded)
    assert list(tmp_path.iterdir()) == []


def test_rejects_oversized_upload(settings):
    settings.MAX_UPLOAD_SIZE_BYTES = 20
    settings.MAX_UPLOAD_SIZE_MB = 1
    uploaded = SimpleUploadedFile("big.csv", b"Name,Email\nSrinivas,srinivas@gmail.com\n")
    with pytest.raises(FileValidationError, match="maximum allowed size"):
        process_uploaded_file(uploaded)
