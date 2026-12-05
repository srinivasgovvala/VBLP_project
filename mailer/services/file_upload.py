"""File upload validation, format auto-detection, and temporary file lifecycle management."""

from dataclasses import dataclass
import os
import re
import tempfile
from typing import Iterable, NamedTuple
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

ALLOWED_EXTENSIONS = {".csv", ".xlsx", ".xls", ".txt"}
XLSX_MAGIC = b"PK\x03\x04"
XLS_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
STRICT_EMAIL_RE = re.compile(r"^[^\s,;<>\"']+@[^\s,;<>\"']+\.[^\s,;<>\"']+$")


class FileValidationError(Exception):
    """Raised when an uploaded recipient file fails format, schema, or size validation."""


class RecipientRecord(NamedTuple):
    """Validated recipient record containing only Name and Email."""

    name: str
    email: str


@dataclass(frozen=True)
class ParseResult:
    """Aggregate outcome of parsing an uploaded recipient file."""

    file_format: str
    recipients: list[RecipientRecord]
    valid_count: int
    invalid_count: int
    duplicate_count: int
    suppressed_count: int


def trim_trailing_empty(cells: Iterable[object]) -> list[str]:
    """Convert row cells to stripped strings and remove trailing empty cells."""
    values = ["" if cell is None else str(cell).strip() for cell in cells]
    while values and values[-1] == "":
        values.pop()
    return values


def validate_two_column_header(raw_header: Iterable[object]) -> None:
    """Ensure the header contains strictly the two fields: Name and Email."""
    cleaned = [cell.lstrip("\ufeff").strip().lower() for cell in trim_trailing_empty(raw_header)]
    if cleaned != ["name", "email"]:
        raise FileValidationError(
            "Invalid file schema. The file must contain only two fields in order: Name and Email."
        )


def _is_clean_text(value: str, max_length: int) -> bool:
    if not value or len(value) > max_length:
        return False
    return "\r" not in value and "\n" not in value and "\x00" not in value


def _is_valid_email_address(email: str) -> bool:
    if not _is_clean_text(email, 254):
        return False
    if not STRICT_EMAIL_RE.match(email):
        return False
    try:
        validate_email(email)
    except ValidationError:
        return False
    return True


def normalize_and_validate_rows(
    raw_rows: Iterable[tuple[str, str] | None],
    suppressed_emails: set[str],
    max_recipients: int,
) -> tuple[list[RecipientRecord], int, int, int]:
    """Validate, deduplicate, and filter raw (name, email) pairs without exposing PII."""
    recipients: list[RecipientRecord] = []
    seen_emails: set[str] = set()
    invalid_count = 0
    duplicate_count = 0
    suppressed_count = 0

    for item in raw_rows:
        if item is None:
            invalid_count += 1
            continue
        raw_name, raw_email = item
        name = raw_name.strip()
        email = raw_email.strip().lower()

        if not _is_clean_text(name, 150) or not _is_valid_email_address(email):
            invalid_count += 1
            continue

        if email in seen_emails:
            duplicate_count += 1
            continue

        seen_emails.add(email)

        if email in suppressed_emails:
            suppressed_count += 1
            continue

        if len(recipients) >= max_recipients:
            raise FileValidationError(
                f"Recipient limit exceeded. Maximum allowed recipients per campaign is {max_recipients}."
            )

        recipients.append(RecipientRecord(name=name, email=email))

    return recipients, invalid_count, duplicate_count, suppressed_count


def detect_file_format(filename: str, head_bytes: bytes) -> str:
    """Identify and verify the uploaded file format from extension and file signature."""
    ext = os.path.splitext((filename or "").strip().lower())[1]
    if ext not in ALLOWED_EXTENSIONS:
        raise FileValidationError(
            "Unsupported file format. Please upload a .csv, .xlsx, .xls, or .txt file."
        )

    if not head_bytes:
        raise FileValidationError("The uploaded file is empty.")

    if head_bytes.startswith(XLSX_MAGIC):
        if ext != ".xlsx":
            raise FileValidationError("File content appears to be .xlsx, which does not match its extension.")
        return "xlsx"

    if head_bytes.startswith(XLS_MAGIC):
        if ext != ".xls":
            raise FileValidationError("File content appears to be .xls, which does not match its extension.")
        return "xls"

    if ext in {".xlsx", ".xls"}:
        raise FileValidationError(f"The uploaded {ext} file is corrupted or not a valid Excel workbook.")

    if b"\x00" in head_bytes:
        raise FileValidationError("Binary content is not allowed in CSV or TXT recipient files.")

    return "csv" if ext == ".csv" else "txt"


def read_text_with_fallback(file_path: str) -> str:
    """Decode text file content supporting UTF-8 (with BOM) and CP1252."""
    with open(file_path, "rb") as handle:
        raw = handle.read()
    for encoding in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise FileValidationError("Unable to decode text file. Please save it using UTF-8 encoding.")


def process_uploaded_file(uploaded_file, suppressed_emails: set[str] | None = None) -> ParseResult:
    """Validate an uploaded file, parse it via the matching processor, and delete the temp file."""
    if uploaded_file is None:
        raise FileValidationError("Please select a recipient file to upload.")

    max_bytes = getattr(settings, "MAX_UPLOAD_SIZE_BYTES", 5 * 1024 * 1024)
    if uploaded_file.size == 0:
        raise FileValidationError("The uploaded file is empty.")
    if uploaded_file.size > max_bytes:
        max_mb = getattr(settings, "MAX_UPLOAD_SIZE_MB", 5)
        raise FileValidationError(f"File exceeds the maximum allowed size of {max_mb} MB.")

    temp_path: str | None = None
    ext = os.path.splitext((uploaded_file.name or "").strip().lower())[1]

    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=ext or ".upload") as tmp:
            temp_path = tmp.name
            for chunk in uploaded_file.chunks():
                tmp.write(chunk)

        with open(temp_path, "rb") as probe:
            head_bytes = probe.read(16)

        file_format = detect_file_format(uploaded_file.name, head_bytes)

        if file_format == "csv":
            from .csv_processor import parse_csv_file

            raw_rows = parse_csv_file(temp_path)
        elif file_format in {"xlsx", "xls"}:
            from .excel_processor import parse_excel_file

            raw_rows = parse_excel_file(temp_path, file_format)
        else:
            from .txt_processor import parse_txt_file

            raw_rows = parse_txt_file(temp_path)

        max_recipients = getattr(settings, "MAX_RECIPIENTS_PER_CAMPAIGN", 10000)
        recipients, invalid_count, duplicate_count, suppressed_count = normalize_and_validate_rows(
            raw_rows=raw_rows,
            suppressed_emails=suppressed_emails or set(),
            max_recipients=max_recipients,
        )

        if not recipients:
            raise FileValidationError(
                "No valid, subscribed recipients were found in the uploaded file."
            )

        return ParseResult(
            file_format=file_format,
            recipients=recipients,
            valid_count=len(recipients),
            invalid_count=invalid_count,
            duplicate_count=duplicate_count,
            suppressed_count=suppressed_count,
        )
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
