import datetime

import pytest

from services.date_validation import (
    InvalidDateError,
    validate_birthdate,
    validate_missing_birthdate_changes,
)


class TestValidateBirthdate:
    def test_valid_full_date(self):
        result = validate_birthdate("1990-05-15")
        assert result == {"value": "1990-05-15", "precision": "day"}

    def test_valid_month_precision(self):
        result = validate_birthdate("1990-05")
        assert result == {"value": "1990-05", "precision": "month"}

    def test_valid_year_precision(self):
        result = validate_birthdate("1990")
        assert result == {"value": "1990", "precision": "year"}

    def test_whitespace_stripped(self):
        result = validate_birthdate("  1990-05-15  ")
        assert result == {"value": "1990-05-15", "precision": "day"}

    def test_zero_padding_normalized(self):
        # input with single digit month/day should be rejected by regex (requires two digits)
        # but we can test that normalized output is zero-padded
        result = validate_birthdate("1990-05-05")
        assert result["value"] == "1990-05-05"

    def test_invalid_empty(self):
        with pytest.raises(InvalidDateError, match="Date cannot be empty"):
            validate_birthdate("")

    def test_invalid_only_whitespace(self):
        with pytest.raises(InvalidDateError, match="Date cannot be empty"):
            validate_birthdate("   ")

    def test_invalid_format(self):
        with pytest.raises(InvalidDateError, match="YYYY, YYYY-MM, or YYYY-MM-DD"):
            validate_birthdate("05/15/1990")

    def test_invalid_calendar_date(self):
        with pytest.raises(InvalidDateError, match="Invalid calendar date"):
            validate_birthdate("1990-02-30")

    def test_invalid_month(self):
        with pytest.raises(InvalidDateError, match="Invalid month"):
            validate_birthdate("1990-13")

    def test_year_below_minimum(self):
        with pytest.raises(InvalidDateError, match="Year must be >= 1000"):
            validate_birthdate("0999")

    def test_future_date_day_precision(self):
        future = datetime.date.today() + datetime.timedelta(days=1)
        with pytest.raises(InvalidDateError, match="cannot be in the future"):
            validate_birthdate(future.isoformat())

    def test_future_date_month_precision(self):
        # next month
        today = datetime.date.today()
        if today.month == 12:
            next_month = datetime.date(today.year + 1, 1, 1)
        else:
            next_month = datetime.date(today.year, today.month + 1, 1)
        with pytest.raises(InvalidDateError, match="cannot be in the future"):
            validate_birthdate(f"{next_month.year:04d}-{next_month.month:02d}")

    def test_future_date_year_precision(self):
        next_year = datetime.date.today().year + 1
        with pytest.raises(InvalidDateError, match="cannot be in the future"):
            validate_birthdate(str(next_year))

    def test_boundary_today_allowed(self):
        today = datetime.date.today()
        result = validate_birthdate(today.isoformat())
        assert result["precision"] == "day"

    def test_boundary_this_month_allowed(self):
        today = datetime.date.today()
        result = validate_birthdate(f"{today.year:04d}-{today.month:02d}")
        assert result["precision"] == "month"

    def test_boundary_this_year_allowed(self):
        today = datetime.date.today()
        result = validate_birthdate(str(today.year))
        assert result["precision"] == "year"

    def test_leap_day_valid(self):
        result = validate_birthdate("2020-02-29")
        assert result == {"value": "2020-02-29", "precision": "day"}

    def test_leap_day_invalid_non_leap_year(self):
        with pytest.raises(InvalidDateError, match="Invalid calendar date"):
            validate_birthdate("2019-02-29")

    def test_non_string_input(self):
        with pytest.raises(InvalidDateError, match="Date must be a string"):
            validate_birthdate(123)  # type: ignore


class TestValidateMissingBirthdateChanges:
    def test_extracts_date_from_various_keys(self):
        changes = {"date": "1990-05-15"}
        result = validate_missing_birthdate_changes(changes)
        assert result == {"value": "1990-05-15", "precision": "day"}

        changes = {"value": "1990-05"}
        result = validate_missing_birthdate_changes(changes)
        assert result == {"value": "1990-05", "precision": "month"}

        changes = {"birthdate": "1990"}
        result = validate_missing_birthdate_changes(changes)
        assert result == {"value": "1990", "precision": "year"}

        changes = {"birth_date": "1990-05-15"}
        result = validate_missing_birthdate_changes(changes)
        assert result == {"value": "1990-05-15", "precision": "day"}

    def test_returns_none_when_no_date_key(self):
        changes = {"label": "Updated label", "action": "Updated action"}
        result = validate_missing_birthdate_changes(changes)
        assert result is None

    def test_ignores_empty_string(self):
        changes = {"date": "  "}
        result = validate_missing_birthdate_changes(changes)
        assert result is None

    def test_raises_on_invalid_date(self):
        changes = {"date": "invalid"}
        with pytest.raises(InvalidDateError, match="YYYY, YYYY-MM, or YYYY-MM-DD"):
            validate_missing_birthdate_changes(changes)


class TestValidateInlineEditRequestDate:
    def test_validates_missing_birthdate_task_type(self, temp_db, monkeypatch):
        import app as flask_app
        from services.task_edit_service import validate_inline_edit_request

        flask_app.app.config["TESTING"] = True
        monkeypatch.delenv("SCOUT_INLINE_EDITING_ENABLED", raising=False)
        monkeypatch.delenv("INLINE_EDITING_ENABLED", raising=False)
        monkeypatch.delenv("SCOUT_READ_ONLY", raising=False)
        monkeypatch.delenv("READ_ONLY_MODE", raising=False)
        monkeypatch.delenv("READ_ONLY", raising=False)
        monkeypatch.setitem(flask_app.app.config, "INLINE_EDITING_ENABLED", None)
        monkeypatch.setitem(flask_app.app.config, "READ_ONLY_MODE", None)

        # Valid date should pass
        payload = {
            "qid": "Q42",
            "taskType": "missing_birthdate",
            "changes": {"date": "1990-05-15"},
        }
        result = validate_inline_edit_request(payload)
        assert result["taskType"] == "missing_birthdate"
        assert result["changes"]["_validated_date"] == {"value": "1990-05-15", "precision": "day"}

        # Invalid date should raise ValueError
        payload["changes"]["date"] = "1990-02-30"
        with pytest.raises(ValueError, match="Invalid calendar date"):
            validate_inline_edit_request(payload)

        # Missing date key should pass (no date provided)
        payload["changes"] = {"label": "Updated label"}
        result = validate_inline_edit_request(payload)
        assert "_validated_date" not in result["changes"]

        # Other task types should not trigger date validation
        payload["taskType"] = "missing_birthdate"
        payload["changes"] = {"date": "invalid"}
        with pytest.raises(ValueError, match="YYYY, YYYY-MM, or YYYY-MM-DD"):
            validate_inline_edit_request(payload)

        payload["taskType"] = "missing_genre"
        payload["changes"] = {"date": "1990-05-15"}
        result = validate_inline_edit_request(payload)
        assert "_validated_date" not in result["changes"]
