"""CSV recipient file processor enforcing strictly two columns: Name and Email."""

import csv
import io
from .file_upload import (
    FileValidationError,
    read_text_with_fallback,
    trim_trailing_empty,
    validate_two_column_header,
)


def parse_csv_file(file_path: str) -> list[tuple[str, str] | None]:
    """Parse a CSV file and return raw (name, email) pairs or None for malformed rows."""
    content = read_text_with_fallback(file_path)
    reader = csv.reader(io.StringIO(content))

    header_row = None
    for row in reader:
        trimmed = trim_trailing_empty(row)
        if trimmed:
            header_row = trimmed
            break

    if header_row is None:
        raise FileValidationError("The CSV file contains no header or recipient rows.")

    validate_two_column_header(header_row)

    parsed_rows: list[tuple[str, str] | None] = []
    for row in reader:
        trimmed = trim_trailing_empty(row)
        if not trimmed:
            continue
        if len(trimmed) != 2:
            parsed_rows.append(None)
            continue
        parsed_rows.append((trimmed[0], trimmed[1]))

    if not parsed_rows:
        raise FileValidationError("The CSV file contains headers only and no recipient records.")

    return parsed_rows
