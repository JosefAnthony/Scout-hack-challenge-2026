import pytest

from services.url_validation import (
    InvalidUrlError,
    validate_official_website_url,
    validate_url,
)


class TestValidateUrl:
    def test_valid_http_url(self):
        assert validate_url("http://example.com") == "http://example.com"

    def test_valid_https_url(self):
        assert validate_url("https://example.com") == "https://example.com"

    def test_valid_url_with_path_and_query(self):
        assert (
            validate_url("https://example.com/path?query=value#fragment")
            == "https://example.com/path?query=value#fragment"
        )

    def test_valid_url_with_port(self):
        assert validate_url("http://example.com:8080") == "http://example.com:8080"

    def test_valid_url_with_ipv4(self):
        assert validate_url("http://192.168.1.1") == "http://192.168.1.1"

    def test_valid_url_with_ipv6(self):
        assert validate_url("http://[2001:db8::1]") == "http://[2001:db8::1]"

    def test_uppercase_scheme_normalized(self):
        assert validate_url("HTTP://example.com") == "http://example.com"
        assert validate_url("HTTPS://example.com") == "https://example.com"

    def test_leading_trailing_whitespace_stripped(self):
        assert validate_url("  https://example.com  ") == "https://example.com"

    def test_invalid_empty_string(self):
        with pytest.raises(InvalidUrlError, match="URL cannot be empty"):
            validate_url("")

    def test_invalid_only_whitespace(self):
        with pytest.raises(InvalidUrlError, match="URL cannot be empty"):
            validate_url("   ")

    def test_invalid_scheme_ftp(self):
        with pytest.raises(InvalidUrlError, match="Only HTTP and HTTPS URLs are allowed"):
            validate_url("ftp://example.com")

    def test_invalid_scheme_javascript(self):
        with pytest.raises(InvalidUrlError, match="Unsafe URL scheme"):
            validate_url("javascript:alert(1)")

    def test_invalid_scheme_data(self):
        with pytest.raises(InvalidUrlError, match="Unsafe URL scheme"):
            validate_url("data:text/html,<script>alert(1)</script>")

    def test_invalid_scheme_vbscript(self):
        with pytest.raises(InvalidUrlError, match="Unsafe URL scheme"):
            validate_url("vbscript:msgbox(1)")

    def test_invalid_no_host(self):
        with pytest.raises(InvalidUrlError, match="URL must contain a valid host"):
            validate_url("http:///path")

    def test_invalid_credentials_rejected(self):
        with pytest.raises(InvalidUrlError, match="embedded credentials"):
            validate_url("http://user:pass@example.com")

    def test_invalid_credentials_with_at_in_path_allowed(self):
        # URL with @ in path should be allowed (e.g., http://example.com/@user)
        assert validate_url("http://example.com/@user") == "http://example.com/@user"

    def test_invalid_exceeds_max_length(self):
        long_url = "http://example.com/" + "a" * 3000
        with pytest.raises(InvalidUrlError, match="exceeds maximum length"):
            validate_url(long_url)

    def test_invalid_non_string(self):
        with pytest.raises(InvalidUrlError, match="URL must be a string"):
            validate_url(123)  # type: ignore


class TestValidateOfficialWebsiteUrl:
    def test_extracts_url_from_various_keys(self):
        changes = {"url": "https://example.com"}
        assert validate_official_website_url(changes) == "https://example.com"

        changes = {"value": "https://example.com"}
        assert validate_official_website_url(changes) == "https://example.com"

        changes = {"website": "https://example.com"}
        assert validate_official_website_url(changes) == "https://example.com"

        changes = {"official_website": "https://example.com"}
        assert validate_official_website_url(changes) == "https://example.com"

        changes = {"officialWebsite": "https://example.com"}
        assert validate_official_website_url(changes) == "https://example.com"

        changes = {"claim": "https://example.com"}
        assert validate_official_website_url(changes) == "https://example.com"

        changes = {"newValue": "https://example.com"}
        assert validate_official_website_url(changes) == "https://example.com"

    def test_returns_none_when_no_url_key_present(self):
        changes = {"label": "Updated label", "action": "Updated action"}
        assert validate_official_website_url(changes) is None

    def test_raises_on_invalid_url(self):
        changes = {"url": "javascript:alert(1)"}
        with pytest.raises(InvalidUrlError, match="Unsafe URL scheme"):
            validate_official_website_url(changes)

    def test_validates_and_normalizes(self):
        changes = {"url": "  HTTP://EXAMPLE.COM  "}
        assert validate_official_website_url(changes) == "http://example.com"


class TestValidateInlineEditRequestUrl:
    def test_validates_missing_official_website_task_type(self, temp_db, monkeypatch):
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

        # Valid URL should pass
        payload = {
            "qid": "Q42",
            "taskType": "missing_official_website",
            "changes": {"url": "https://example.com"},
        }
        result = validate_inline_edit_request(payload)
        assert result["taskType"] == "missing_official_website"

        # Invalid URL should raise ValueError
        payload["changes"]["url"] = "javascript:alert(1)"
        with pytest.raises(ValueError, match="Unsafe URL scheme"):
            validate_inline_edit_request(payload)

        # Missing URL key should pass (no URL provided)
        payload["changes"] = {"label": "Updated label"}
        result = validate_inline_edit_request(payload)
        assert result["taskType"] == "missing_official_website"

        # Other task types should not trigger URL validation
        payload["taskType"] = "missing_birthdate"
        payload["changes"] = {"url": "javascript:alert(1)"}
        result = validate_inline_edit_request(payload)
        assert result["taskType"] == "missing_birthdate"
