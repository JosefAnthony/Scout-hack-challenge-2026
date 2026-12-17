"""Server-side date validation for birth dates."""

import datetime
import re
from typing import Literal

MIN_YEAR = 1000
_DATE_DAY_PATTERN = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_DATE_MONTH_PATTERN = re.compile(r"^(\d{4})-(\d{2})$")
_DATE_YEAR_PATTERN = re.compile(r"^(\d{4})$")


class InvalidDateError(ValueError):
    """Raised when a submitted date fails validation."""


def _parse_date(value: str) -> tuple[datetime.date, Literal["day", "month", "year"]]:
    """Parse a date string and return a date object and its precision.

    Supported formats:
    - YYYY-MM-DD (day precision)
    - YYYY-MM (month precision)
    - YYYY (year precision)

    Returns the first day of the month/year for month/year precision.
    """
    if not isinstance(value, str):
        raise InvalidDateError("Date must be a string")

    value = value.strip()
    if not value:
        raise InvalidDateError("Date cannot be empty")

    match = _DATE_DAY_PATTERN.match(value)
    if match:
        year, month, day = map(int, match.groups())
        try:
            return datetime.date(year, month, day), "day"
        except ValueError:
            raise InvalidDateError(f"Invalid calendar date: {value}")

    match = _DATE_MONTH_PATTERN.match(value)
    if match:
        year, month = map(int, match.groups())
        if not 1 <= month <= 12:
            raise InvalidDateError(f"Invalid month: {month}")
        return datetime.date(year, month, 1), "month"

    match = _DATE_YEAR_PATTERN.match(value)
    if match:
        year = int(match.group(1))
        return datetime.date(year, 1, 1), "year"

    raise InvalidDateError(
        "Date must be in YYYY, YYYY-MM, or YYYY-MM-DD format"
    )


def validate_birthdate(
    date_value: str,
    *,
    min_year: int = MIN_YEAR,
    max_date: datetime.date | None = None,
) -> dict[str, str]:
    """Validate a birth date string.

    Returns a dict with keys:
    - "value": the normalized date string (YYYY-MM-DD, YYYY-MM, or YYYY)
    - "precision": "day", "month", or "year"

    Raises InvalidDateError if the date is invalid, out of bounds, or in the future.
    """
    if max_date is None:
        max_date = datetime.date.today()

    parsed_date, precision = _parse_date(date_value)

    # Year boundary
    if parsed_date.year < min_year:
        raise InvalidDateError(f"Year must be >= {min_year}")

    # Future date check (compare with appropriate precision)
    if precision == "day":
        if parsed_date > max_date:
            raise InvalidDateError("Birth date cannot be in the future")
    elif precision == "month":
        # Compare year and month
        if (parsed_date.year, parsed_date.month) > (max_date.year, max_date.month):
            raise InvalidDateError("Birth date cannot be in the future")
    else:  # year
        if parsed_date.year > max_date.year:
            raise InvalidDateError("Birth date cannot be in the future")

    # Normalize output to the same format as input (but with zero-padded month/day)
    if precision == "day":
        normalized = parsed_date.isoformat()
    elif precision == "month":
        normalized = f"{parsed_date.year:04d}-{parsed_date.month:02d}"
    else:
        normalized = str(parsed_date.year)

    return {"value": normalized, "precision": precision}


def validate_missing_birthdate_changes(changes: dict) -> dict[str, str] | None:
    """Extract and validate a birth date from changes dict.

    Looks for keys: "date", "value", "birthdate", "birth_date".
    Returns the validation result dict (value, precision) if a date is present,
    otherwise returns None.
    """
    for key in ("date", "value", "birthdate", "birth_date"):
        if key in changes and isinstance(changes[key], str):
            stripped = changes[key].strip()
            if stripped:
                return validate_birthdate(stripped)
    return None
