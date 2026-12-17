import json
import re

import pytest
from markupsafe import Markup

from services import i18n
from services.i18n import (
    COOKIE_NAME,
    DEFAULT_LANGUAGE,
    TRANSLATIONS_DIR,
    available_languages,
    normalize_language,
    translate,
)


@pytest.fixture
def client(temp_db):
    import app as flask_app
    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as c:
        yield c


def html_lang(response):
    match = re.search(r'<html lang="([^"]+)"', response.get_data(as_text=True))
    return match.group(1) if match else None


def cookie_value(response):
    for header in response.headers.getlist("Set-Cookie"):
        if header.startswith(f"{COOKIE_NAME}="):
            return header.split(";", 1)[0].split("=", 1)[1]
    return None


# ================= MESSAGE FILES =================

def _messages(code):
    data = json.loads((TRANSLATIONS_DIR / f"{code}.json").read_text(encoding="utf-8"))
    data.pop("@metadata", None)
    return data


SHIPPED_LANGUAGES = {
    "en": "English",
    "fr": "Français",
    "ha": "Hausa",
    "ig": "Igbo",
    "sw": "Kiswahili",
    "yo": "Yorùbá",
}


def test_english_is_available_and_listed_first():
    codes = [language.code for language in available_languages()]
    assert codes[0] == DEFAULT_LANGUAGE
    assert "qqq" not in codes


def test_shipped_languages_are_available_with_autonyms():
    names = {language.code: language.name for language in available_languages()}
    for code, name in SHIPPED_LANGUAGES.items():
        assert names.get(code) == name


@pytest.mark.parametrize("code", sorted(set(SHIPPED_LANGUAGES) - {"en"}))
def test_shipped_translations_are_complete(code):
    missing = set(_messages("en")) - set(_messages(code))
    assert not missing, f"{code}.json is missing: {sorted(missing)}"


@pytest.mark.parametrize("code", sorted(set(SHIPPED_LANGUAGES) - {"en"}))
def test_shipped_translations_keep_parameters(code):
    english = _messages("en")
    for key, text in _messages(code).items():
        assert set(re.findall(r"\$\d+", text)) == set(re.findall(r"\$\d+", english[key])), key


def test_translations_only_use_keys_defined_in_english():
    english = set(_messages("en"))
    for language in available_languages():
        extra = set(_messages(language.code)) - english
        assert not extra, f"{language.code}.json has unknown keys: {sorted(extra)}"


def test_every_english_message_is_documented_for_translators():
    assert set(_messages("en")) == set(_messages("qqq"))


def test_every_language_has_an_autonym():
    for language in available_languages():
        assert language.name and language.name != language.code


def test_used_message_keys_exist_in_english():
    templates = TRANSLATIONS_DIR.parent / "templates"
    used = set()
    for template in templates.glob("*.html"):
        used |= set(re.findall(r"\bt\('(scout-[a-z0-9-]+)'", template.read_text(encoding="utf-8")))
    assert used, "templates should use translated messages"
    assert used <= set(_messages("en")), sorted(used - set(_messages("en")))


# ================= NORMALIZATION =================

@pytest.mark.parametrize("value, expected", [
    ("fr", "fr"),
    ("FR", "fr"),
    (" fr ", "fr"),
    ("fr-CA", "fr"),
    ("fr_FR", "fr"),
    ("en", "en"),
    ("xx", None),
    ("zz-ZZ", None),
    ("", None),
    (None, None),
    ("../en", None),
    ("en;q=1", None),
    ("<script>", None),
])
def test_normalize_language(value, expected):
    assert normalize_language(value) == expected


# ================= TRANSLATE =================

def test_translate_returns_requested_language():
    assert translate("scout-finder-country", "fr") == "Pays"


def test_translate_falls_back_to_english_for_missing_message(monkeypatch):
    monkeypatch.setitem(i18n.MESSAGES, "fr", {})
    assert translate("scout-finder-country", "fr") == "Country"


def test_translate_falls_back_to_english_for_unknown_language():
    assert translate("scout-finder-country", "xx") == "Country"


def test_translate_returns_key_for_unknown_message():
    assert translate("scout-does-not-exist", "fr") == "scout-does-not-exist"


def test_translate_escapes_text_and_plain_params(monkeypatch):
    monkeypatch.setitem(i18n.MESSAGES, "en", {"scout-x": "<b>$1</b> & $2"})
    result = translate("scout-x", "en", "<i>", Markup("<a>ok</a>"))
    assert isinstance(result, Markup)
    assert result == "&lt;b&gt;&lt;i&gt;&lt;/b&gt; &amp; <a>ok</a>"


def test_translate_leaves_unfilled_params():
    assert translate("scout-footer-data", "en") == "Data from the $1"


# ================= LANGUAGE RESOLUTION =================

def test_default_language_is_english(client):
    response = client.get("/")
    assert html_lang(response) == "en"
    assert "Find tasks" in response.get_data(as_text=True)


def test_cookie_preference_is_applied(client):
    client.set_cookie(COOKIE_NAME, "fr")
    response = client.get("/")
    body = response.get_data(as_text=True)
    assert html_lang(response) == "fr"
    assert "Trouver des tâches" in body
    assert "Find tasks" not in body


def test_unsupported_cookie_falls_back_to_english(client):
    client.set_cookie(COOKIE_NAME, "xx")
    assert html_lang(client.get("/")) == "en"


def test_accept_language_is_used_without_a_preference(client):
    response = client.get("/", headers={"Accept-Language": "de;q=0.9, fr-BE;q=0.8"})
    assert html_lang(response) == "fr"


def test_unsupported_accept_language_falls_back_to_english(client):
    response = client.get("/", headers={"Accept-Language": "de, it;q=0.5"})
    assert html_lang(response) == "en"


def test_cookie_beats_accept_language(client):
    client.set_cookie(COOKIE_NAME, "en")
    response = client.get("/", headers={"Accept-Language": "fr"})
    assert html_lang(response) == "en"


def test_uselang_overrides_cookie_for_one_view_only(client):
    client.set_cookie(COOKIE_NAME, "en")
    response = client.get("/?uselang=fr")
    assert html_lang(response) == "fr"
    assert cookie_value(response) is None
    assert html_lang(client.get("/")) == "en"


def test_unsupported_uselang_is_ignored(client):
    client.set_cookie(COOKIE_NAME, "fr")
    assert html_lang(client.get("/?uselang=xx")) == "fr"


def test_html_pages_vary_on_language_inputs(client):
    response = client.get("/")
    assert "Cookie" in response.vary
    assert "Accept-Language" in response.vary


def test_api_responses_do_not_vary_on_language(client, monkeypatch):
    from routes import tasks as tasks_routes
    monkeypatch.setattr(tasks_routes, "get_countries", lambda: [])
    response = client.get("/api/tasks/countries")
    assert "Accept-Language" not in response.vary


# ================= SELECTOR =================

def _option(body, code):
    match = re.search(
        rf'<button class="language-option"[^>]*value="{code}"[^>]*>(.*?)</button>',
        body, re.S,
    )
    assert match, f"no menu option for {code}"
    return match.group(0)


def test_selector_shows_current_language_on_trigger(client):
    client.set_cookie(COOKIE_NAME, "sw")
    body = client.get("/").get_data(as_text=True)
    assert "data-language-menu" in body
    assert re.search(r'class="language-current" lang="sw" dir="ltr">Kiswahili<', body)


def test_selector_marks_only_the_current_language(client):
    client.set_cookie(COOKIE_NAME, "fr")
    body = client.get("/").get_data(as_text=True)
    assert 'aria-current="true"' in _option(body, "fr")
    assert body.count('aria-current="true"') == 1


def test_selector_options_show_autonym_and_english_name(client):
    body = client.get("/").get_data(as_text=True)
    swahili = _option(body, "sw")
    assert 'lang="sw"' in swahili and ">Kiswahili<" in swahili
    assert '<span class="language-option-english" lang="en">Swahili</span>' in swahili
    assert ">Yoruba<" in _option(body, "yo")


def test_selector_omits_english_name_when_identical(client):
    body = client.get("/").get_data(as_text=True)
    for code in ("en", "ha", "ig"):
        assert "language-option-english" not in _option(body, code)


def test_selector_lists_every_language_in_order(client):
    body = client.get("/").get_data(as_text=True)
    codes = re.findall(r'class="language-option"[^>]*value="([a-z-]+)"', body)
    assert codes == [language.code for language in available_languages()]


def test_selector_returns_to_current_page(client):
    body = client.get("/?login=denied").get_data(as_text=True)
    assert 'name="next" value="/?login=denied"' in body


def test_set_language_stores_preference_and_redirects(client):
    response = client.post("/language", data={"lang": "fr", "next": "/campaigns"})
    assert response.status_code == 302
    assert response.headers["Location"] == "/campaigns"
    assert cookie_value(response) == "fr"
    set_cookie = response.headers["Set-Cookie"]
    assert "HttpOnly" in set_cookie
    assert "SameSite=Lax" in set_cookie
    assert "Max-Age=" in set_cookie
    assert html_lang(client.get("/")) == "fr"


def test_set_language_normalizes_regional_codes(client):
    response = client.post("/language", data={"lang": "fr-CA", "next": "/"})
    assert cookie_value(response) == "fr"


def test_set_language_ignores_unsupported_language(client):
    client.set_cookie(COOKIE_NAME, "fr")
    response = client.post("/language", data={"lang": "xx", "next": "/"})
    assert response.status_code == 302
    assert cookie_value(response) is None
    assert html_lang(client.get("/")) == "fr"


@pytest.mark.parametrize("unsafe", [
    "https://evil.example/",
    "//evil.example/",
    "/\\evil.example",
    "javascript:alert(1)",
    "",
])
def test_set_language_never_redirects_off_site(client, unsafe):
    response = client.post("/language", data={"lang": "fr", "next": unsafe})
    assert response.headers["Location"] == "/"


def test_set_language_drops_uselang_from_return_url(client):
    response = client.post(
        "/language", data={"lang": "en", "next": "/?uselang=fr&login=denied"}
    )
    assert response.headers["Location"] == "/?login=denied"


@pytest.mark.parametrize("code", sorted(SHIPPED_LANGUAGES))
def test_each_shipped_language_renders(client, code):
    client.set_cookie(COOKIE_NAME, code)
    response = client.get("/")
    body = response.get_data(as_text=True)
    assert response.status_code == 200
    assert html_lang(response) == code
    assert f">{translate('scout-finder-submit', code)}</button>" in body


def test_finder_strings_are_translated_without_template_changes(client):
    client.set_cookie(COOKIE_NAME, "fr")
    body = client.get("/").get_data(as_text=True)

    for expected in (
        "Difficulté",
        "Toutes les difficultés",
        "Chargement des tâches…",
        "Tâches",
    ):
        assert expected in body

    # Task-card guidance is rendered by JavaScript from the same catalog.
    for expected in (
        "Manquant :",
        "À faire :",
        "Où chercher :",
        "Ouvrir dans Wikidata ↗",
    ):
        assert json.dumps(expected, ensure_ascii=True)[1:-1] in body

    for english in (
        "Any difficulty",
        "Loading tasks…",
        "What to do:",
        "Where to look:",
        "Open in Wikidata ↗",
    ):
        assert english not in body


def test_login_notices_are_translated(client):
    client.set_cookie(COOKIE_NAME, "fr")

    denied = client.get("/?login=denied").get_data(as_text=True)
    assert "La connexion a été annulée." in denied
    assert "Sign-in was cancelled." not in denied

    not_configured = client.get("/?login=not-configured").get_data(as_text=True)
    assert "La connexion n’est pas configurée sur ce serveur." in not_configured

    failed = client.get("/?login=error").get_data(as_text=True)
    assert "La connexion n’a pas abouti. Veuillez réessayer." in failed


def test_account_links_use_the_translation_catalog(client):
    client.set_cookie(COOKIE_NAME, "fr")
    body = client.get("/").get_data(as_text=True)

    for key in (
        "scout-account-login",
        "scout-account-oauth-help",
    ):
        assert translate(key, "fr") in body
    assert "Why does Scout request Wikimedia access?" not in body


def test_default_language_keeps_the_english_wording(client):
    body = client.get("/?login=denied").get_data(as_text=True)

    assert "Sign-in was cancelled." in body
    assert "Why does Scout request Wikimedia access?" in body


def test_finder_templates_do_not_hardcode_login_or_account_text():
    templates = TRANSLATIONS_DIR.parent / "templates"

    for phrase in (
        "Sign-in was cancelled.",
        "Sign-in is not configured on this server.",
        "Sign-in did not complete.",
        "Your Wikidata user page",
        "Wikimedia editor",
        "Why does Scout request Wikimedia access?",
    ):
        assert phrase not in (templates / "index.html").read_text(encoding="utf-8")
        assert phrase not in (templates / "_account.html").read_text(encoding="utf-8")


def test_topic_help_text_comes_from_the_translation_catalog():
    template = (TRANSLATIONS_DIR.parent / "templates" / "index.html").read_text(
        encoding="utf-8"
    )

    assert "t('scout-topic-all-help')" in template
    assert "t('scout-topic-entity-types')" in template
    assert "Search tasks across all supported topics." not in template
    assert "Entity type:" not in template


def test_switching_language_keeps_the_finder_search(client):
    search = "/?country=Q1033&topic=musicians&type=missing_birthdate"
    body = client.get(search).get_data(as_text=True)
    assert f'name="next" value="{search.replace("&", "&amp;")}"' in body

    response = client.post("/language", data={"lang": "ha", "next": search + "#results"})
    assert response.headers["Location"] == search + "#results"
