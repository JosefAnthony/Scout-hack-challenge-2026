"""Persist non-sensitive signed-in user preferences."""

from contextlib import closing

from database.db import ensure_schema, get_connection
from services.i18n import DEFAULT_LANGUAGE, LANGUAGES

ALLOWED_TASK_DENSITIES = {"comfortable", "compact"}
DEFAULT_PREFERENCES = {
    "locale": DEFAULT_LANGUAGE,
    "task_density": "comfortable",
}


def normalize_locale(value):
    if isinstance(value, str):
        candidate = value.strip().lower().replace("_", "-")
        if candidate in LANGUAGES:
            return candidate
        base = candidate.split("-", 1)[0]
        if base in LANGUAGES:
            return base
    return DEFAULT_PREFERENCES["locale"]


def normalize_task_density(value):
    if isinstance(value, str):
        value = value.strip().lower()
        if value in ALLOWED_TASK_DENSITIES:
            return value
    return DEFAULT_PREFERENCES["task_density"]


def validate_preferences(values):
    if not isinstance(values, dict):
        raise ValueError("Preferences must be an object.")

    raw_locale = values.get("locale")
    if not isinstance(raw_locale, str):
        raise ValueError("Unsupported locale.")
    candidate = raw_locale.strip().lower().replace("_", "-")
    if candidate not in LANGUAGES and candidate.split("-", 1)[0] not in LANGUAGES:
        raise ValueError("Unsupported locale.")
    locale = normalize_locale(raw_locale)

    density = values.get("task_density")
    if not isinstance(density, str) or density.strip().lower() not in ALLOWED_TASK_DENSITIES:
        raise ValueError("Unsupported task display density.")

    return {"locale": locale, "task_density": density.strip().lower()}


def get_preferences(username):
    if not username:
        return dict(DEFAULT_PREFERENCES)
    ensure_schema()
    with closing(get_connection()) as conn:
        row = conn.execute(
            """
            SELECT locale, task_density
            FROM user_preferences
            WHERE username = ?
            """,
            (username,),
        ).fetchone()
    if row is None:
        return dict(DEFAULT_PREFERENCES)
    return {
        "locale": normalize_locale(row["locale"]),
        "task_density": normalize_task_density(row["task_density"]),
    }


def save_preferences(username, values):
    if not username:
        raise ValueError("Signed-in user required.")
    prefs = validate_preferences(values)
    ensure_schema()
    with closing(get_connection()) as conn:
        with conn:
            conn.execute(
                """
                INSERT INTO user_preferences (username, locale, task_density)
                VALUES (?, ?, ?)
                ON CONFLICT(username) DO UPDATE SET
                    locale = excluded.locale,
                    task_density = excluded.task_density
                """,
                (username, prefs["locale"], prefs["task_density"]),
            )
    return prefs
