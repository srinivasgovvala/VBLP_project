"""Plain-text (.txt) recipient file processor for Name,Email lines."""

import csv
import io
from .file_upload import (
    FileValidationError,
    read_text_with_fallback,
    trim_trailing_empty,
)


def parse_txt_file(file_path: str) -> list[tuple[str, str] | None]:
    """Parse a TXT file of `Name,Email` lines (with or without a `Name,Email` header)."""
    content = read_text_with_fallback(file_path)
    non_empty_lines = [line for line in content.splitlines() if line.strip()]
    if not non_empty_lines:
        raise FileValidationError("The TXT file is empty.")

    parsed_rows: list[tuple[str, str] | None] = []
    first_line_checked = False

    for line in non_empty_lines:
        row = next(csv.reader(io.StringIO(line)))
        trimmed = trim_trailing_empty(row)
        if not first_line_checked:
            first_line_checked = True
            if len(trimmed) != 2:
                raise FileValidationError(
                    "Invalid TXT schema. Each line must contain only two comma-separated fields: Name,Email."
                )
            if [c.lstrip("\ufeff").strip().lower() for c in trimmed] == ["name", "email"]:
                continue

        if len(trimmed) != 2:
            parsed_rows.append(None)
            continue
        parsed_rows.append((trimmed[0], trimmed[1]))

    if not parsed_rows:
        raise FileValidationError("The TXT file contains no recipient records.")

    return parsed_rows
