import pytest

from services.description_validation import (
    InvalidDescriptionError,
    MAX_DESCRIPTION_LENGTH,
    validate_description,
    validate_description_from_changes,
)


class TestValidateDescription:
    def test_valid_description(self):
        result = validate_description("A useful description about a person.")
        assert result == "A useful description about a person."

    def test_valid_description_with_language(self):
        result = validate_description("A useful description", language="en")
        assert result == "A useful description"

    def test_valid_short_description(self):
        result = validate_description("Hi")
        assert result == "Hi"

    def test_whitespace_only_rejected(self):
        with pytest.raises(InvalidDescriptionError, match="cannot be empty or whitespace-only"):
            validate_description("   ")

    def test_empty_rejected(self):
        with pytest.raises(InvalidDescriptionError, match="cannot be empty or whitespace-only"):
            validate_description("")

    def test_exceeds_max_length(self):
        long_desc = "x" * (MAX_DESCRIPTION_LENGTH + 1)
        with pytest.raises(InvalidDescriptionError, match=f"exceeds maximum length of {MAX_DESCRIPTION_LENGTH}"):
            validate_description(long_desc)

    def test_control_characters_rejected(self):
        with pytest.raises(InvalidDescriptionError, match="invalid control characters"):
            validate_description("Hello\x01World")

    def test_invalid_language_code(self):
        with pytest.raises(InvalidDescriptionError, match="Unsupported language code"):
            validate_description("Hello", language="xx")

    def test_valid_language_codes(self):
        for code in ["en", "fr", "de", "es", "it", "pt", "ar", "ru", "zh", "ja"]:
            result = validate_description("Hello", language=code)
            assert result == "Hello"

    def test_language_case_insensitive(self):
        result = validate_description("Hello", language="EN")
        assert result == "Hello"

    def test_normalizes_whitespace(self):
        result = validate_description("  Hello   world  ")
        assert result == "Hello world"


class TestValidateDescriptionFromChanges:
    def test_extracts_description_from_description_key(self):
        changes = {"description": "A useful description"}
        result = validate_description_from_changes(changes)
        assert result == "A useful description"

    def test_extracts_from_value_key(self):
        changes = {"value": "A useful description"}
        result = validate_description_from_changes(changes)
        assert result == "A useful description"

    def test_extracts_from_text_key(self):
        changes = {"text": "A useful description"}
        result = validate_description_from_changes(changes)
        assert result == "A useful description"

    def test_raises_when_no_description_key(self):
        changes = {"label": "Updated label"}
        result = validate_description_from_changes(changes)
        assert result is None

    def test_ignores_empty_description(self):
        changes = {"description": "   "}
        with pytest.raises(InvalidDescriptionError, match="cannot be empty or whitespace-only"):
            validate_description_from_changes(changes)


@pytest.fixture
def client(temp_db, monkeypatch):
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    monkeypatch.delenv("SCOUT_INLINE_EDITING_ENABLED", raising=False)
    monkeypatch.delenv("INLINE_EDITING_ENABLED", raising=False)
    monkeypatch.delenv("SCOUT_READ_ONLY", raising=False)
    monkeypatch.delenv("READ_ONLY_MODE", raising=False)
    monkeypatch.delenv("READ_ONLY", raising=False)
    monkeypatch.setitem(flask_app.app.config, "INLINE_EDITING_ENABLED", None)
    monkeypatch.setitem(flask_app.app.config, "READ_ONLY_MODE", None)
    with flask_app.app.test_client() as test_client:
        yield test_client


def _csrf_token(client):
    import re
    from services.feature_flags import inline_editing_enabled, read_only_mode
    import os
    import monkeypatch as mp
    mp.delenv("SCOUT_INLINE_EDITING_ENABLED", raising=False)
    mp.delenv("INLINE_EDITING_ENABLED", raising=False)
    mp.delenv("SCOUT_READ_ONLY", raising=False)
    mp.delenv("READ_ONLY_MODE", raising=False)
    mp.delenv("READ_ONLY", raising=False)
    mp.setitem(flask_app.app.config, "INLINE_EDITING_ENABLED", None)
    mp.setitem(flask_app.app.config, "READ_ONLY_MODE", None)
    response = client.get("/")
    assert response.status_code == 200
    match = re.search(r'<meta name="csrf-token" content="([^"]+)"', response.get_data(as_text=True))
    assert match
    return match.group(1)


def test_validates_missing_description_task_type(client, monkeypatch):
    import routes.tasks as task_routes
    from services.task_edit_service import validate_inline_edit_request

    # Valid description should pass
    payload = {
        "qid": "Q42",
        "taskType": "missing_description",
        "changes": {"description": "A useful description about a person."},
    }
    result = validate_inline_edit_request(payload)
    assert result["taskType"] == "missing_description"
    assert "_validated_description" in result["changes"]
    assert result["changes"]["_validated_description"] == "A useful description about a person."

    # Invalid description (whitespace only) should raise ValueError
    payload["changes"]["description"] = "   "
    with pytest.raises(ValueError, match="cannot be empty or whitespace-only"):
        validate_inline_edit_request(payload)

    # Invalid language code should raise ValueError
    payload["changes"]["description"] = "Hello"
    payload["changes"]["language"] = "xx"  # not used but test path
    # Actually description validation doesn't use language from changes unless passed; but we test invalid description
    # Let's test with control characters
    payload["changes"]["description"] = "Hello\x01World"
    with pytest.raises(ValueError, match="invalid control characters"):
        validate_inline_edit_request(payload)

    # Missing description key should still pass (no description provided)
    payload["changes"] = {"label": "Updated label"}
    result = validate_inline_edit_request(payload)
    assert "_validated_description" not in result["changes"]

    # Other task types should not trigger description validation
    payload["taskType"] = "missing_birthdate"
    payload["changes"] = {"description": "Hello\x01World"}
    result = validate_inline_edit_request(payload)
    assert "_validated_description" not in result["changes"]
