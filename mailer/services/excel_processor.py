"""Excel (.xlsx and .xls) recipient file processor enforcing Name and Email columns."""

import openpyxl
import xlrd
from .file_upload import (
    FileValidationError,
    trim_trailing_empty,
    validate_two_column_header,
)


def _iter_xlsx_rows(file_path: str) -> list[list[str]]:
    try:
        workbook = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
    except Exception as exc:
        raise FileValidationError("Unable to read .xlsx workbook. Ensure it is a valid Excel file.") from exc

    try:
        sheet = workbook.active
        if sheet is None:
            raise FileValidationError("The Excel workbook has no active worksheet.")
        rows: list[list[str]] = []
        for row in sheet.iter_rows(values_only=True):
            trimmed = trim_trailing_empty(row)
            if trimmed:
                rows.append(trimmed)
        return rows
    finally:
        workbook.close()


def _iter_xls_rows(file_path: str) -> list[list[str]]:
    try:
        workbook = xlrd.open_workbook(file_path)
    except Exception as exc:
        raise FileValidationError("Unable to read .xls workbook. Ensure it is a valid legacy Excel file.") from exc

    if workbook.nsheets == 0:
        raise FileValidationError("The Excel workbook has no worksheets.")

    sheet = workbook.sheet_by_index(0)
    rows: list[list[str]] = []
    for row_idx in range(sheet.nrows):
        trimmed = trim_trailing_empty(sheet.row_values(row_idx))
        if trimmed:
            rows.append(trimmed)
    return rows


def parse_excel_file(file_path: str, file_format: str) -> list[tuple[str, str] | None]:
    """Parse an .xlsx or .xls file and return raw (name, email) pairs."""
    if file_format == "xlsx":
        rows = _iter_xlsx_rows(file_path)
    elif file_format == "xls":
        rows = _iter_xls_rows(file_path)
    else:
        raise FileValidationError("Unsupported Excel format.")

    if not rows:
        raise FileValidationError("The Excel worksheet is empty.")

    validate_two_column_header(rows[0])

    data_rows = rows[1:]
    if not data_rows:
        raise FileValidationError("The Excel worksheet contains headers only and no recipient records.")

    parsed_rows: list[tuple[str, str] | None] = []
    for row in data_rows:
        if len(row) != 2:
            parsed_rows.append(None)
            continue
        parsed_rows.append((row[0], row[1]))

    return parsed_rows
