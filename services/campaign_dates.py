import re
from datetime import date, datetime, timezone
from typing import Optional


_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")


def parse_optional_campaign_date(value, field: str) -> Optional[date]:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not _ISO_DATE.fullmatch(value):
        raise ValueError(
            f"{field.replace('_', ' ').capitalize()} must use YYYY-MM-DD format."
        )
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(
            f"{field.replace('_', ' ').capitalize()} must be a valid date."
        ) from exc


def normalize_campaign_dates(start_date, end_date):
    start = parse_optional_campaign_date(start_date, "start_date")
    end = parse_optional_campaign_date(end_date, "end_date")
    if start and end and end < start:
        raise ValueError("End date must be on or after start date.")
    return (
        start.isoformat() if start else None,
        end.isoformat() if end else None,
    )


def campaign_schedule_status(start_date, end_date, today=None) -> str:
    start_value, end_value = normalize_campaign_dates(start_date, end_date)
    start = parse_optional_campaign_date(start_value, "start_date")
    end = parse_optional_campaign_date(end_value, "end_date")
    current_date = today or datetime.now(timezone.utc).date()

    if start and current_date < start:
        return "upcoming"
    if end and current_date > end:
        return "expired"
    return "active"
