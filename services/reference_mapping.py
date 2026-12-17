"""Map Scout reference editor values to Wikibase reference snaks.

The mapping emits the reference structure accepted in Wikibase edit payloads:

* reference URL (P854) as a string value,
* source title (P1476) as monolingual text, and
* retrieval date (P813) as a Wikibase time value.

All functions are Flask-free and independently testable.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Optional, Union
from urllib.parse import urlsplit

REFERENCE_URL_PROPERTY = "P854"
SOURCE_TITLE_PROPERTY = "P1476"
RETRIEVAL_DATE_PROPERTY = "P813"
REFERENCE_PROPERTY_IDS = (
    REFERENCE_URL_PROPERTY,
    SOURCE_TITLE_PROPERTY,
    RETRIEVAL_DATE_PROPERTY,
)

DATATYPE_URL = "url"
DATATYPE_MONOLINGUALTEXT = "monolingualtext"
DATATYPE_TIME = "time"

DATAVALUE_STRING = "string"
DATAVALUE_MONOLINGUALTEXT = "monolingualtext"
DATAVALUE_TIME = "time"

DEFAULT_SOURCE_TITLE_LANGUAGE = "en"
DEFAULT_TITLE_LANGUAGE = DEFAULT_SOURCE_TITLE_LANGUAGE

GREGORIAN_CALENDAR_MODEL = "http://www.wikidata.org/entity/Q1985727"
CALENDAR_MODEL_GREGORIAN = GREGORIAN_CALENDAR_MODEL

PRECISION_YEAR = 9
PRECISION_MONTH = 10
PRECISION_DAY = 11
WIKIBASE_PRECISION_YEAR = PRECISION_YEAR
WIKIBASE_PRECISION_MONTH = PRECISION_MONTH
WIKIBASE_PRECISION_DAY = PRECISION_DAY
SUPPORTED_DATE_PRECISIONS = frozenset({
    PRECISION_YEAR,
    PRECISION_MONTH,
    PRECISION_DAY,
})

_YEAR_PATTERN = re.compile(r"^(?P<year>\d{4})$")
_MONTH_PATTERN = re.compile(r"^(?P<year>\d{4})-(?P<month>\d{2})$")
_DAY_PATTERN = re.compile(
    r"^(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})$"
)
_DATETIME_PREFIX_PATTERN = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2})[T ]"
)

_URL_FIELD_ALIASES = (
    "referenceUrl",
    "reference_url",
    "referenceURL",
    "referenceLink",
    "reference_link",
    "sourceUrl",
    "source_url",
    "url",
)
_TITLE_FIELD_ALIASES = (
    "sourceTitle",
    "source_title",
    "title",
)
_DATE_FIELD_ALIASES = (
    "retrievalDate",
    "retrieval_date",
    "retrievedDate",
    "retrieved_date",
    "retrievedOn",
    "retrieved_on",
    "retrievedAt",
    "retrieved_at",
    "dateRetrieved",
    "date_retrieved",
    "retrieved",
    "accessDate",
    "access_date",
    "date",
)
_LANGUAGE_FIELD_ALIASES = (
    "language",
    "titleLanguage",
    "title_language",
    "sourceTitleLanguage",
    "source_title_language",
    "lang",
)
_NESTED_REFERENCE_KEYS = (
    "reference",
    "referenceEditor",
    "reference_editor",
    "referenceData",
    "reference_data",
    "changes",
)
_UNSET = object()


class ReferenceMappingError(ValueError):
    """Raised when reference editor input cannot be mapped to Wikibase."""


@dataclass(frozen=True)
class ReferenceEditorModel:
    """Normalized reference values collected by the inline reference editor."""

    reference_url: Optional[str] = None
    source_title: Optional[str] = None
    retrieval_date: Any = None
    language: str = DEFAULT_SOURCE_TITLE_LANGUAGE

    @classmethod
    def from_payload(cls, payload: Any) -> "ReferenceEditorModel":
        """Build a model from a frontend payload using supported field aliases."""
        return parse_reference_model(payload)

    @property
    def url(self) -> Optional[str]:
        return self.reference_url

    @property
    def title(self) -> Optional[str]:
        return self.source_title

    @property
    def retrieved(self) -> Any:
        return self.retrieval_date

    def to_snaks(self) -> dict[str, list[dict[str, Any]]]:
        """Map this model to Wikibase ``snaks`` entries."""
        return build_reference_snaks(self)

    def to_wikibase_reference(self) -> dict[str, Any]:
        """Map this model to a complete Wikibase reference object."""
        return build_wikibase_reference(self)


@dataclass(frozen=True)
class ParsedReferenceDate:
    """Date components and inferred Wikibase precision."""

    year: int
    month: int
    day: int
    precision: int


def _normalize_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.lower())


def _lookup_alias(
    mapping: Mapping[str, Any],
    aliases: tuple[str, ...],
) -> Any:
    normalized = {
        _normalize_key(str(key)): value
        for key, value in mapping.items()
    }
    for alias in aliases:
        key = _normalize_key(alias)
        if key in normalized:
            return normalized[key]
    return None


def _has_any_alias(
    mapping: Mapping[str, Any],
    aliases: tuple[str, ...],
) -> bool:
    normalized_keys = {
        _normalize_key(str(key))
        for key in mapping
    }
    return any(_normalize_key(alias) in normalized_keys for alias in aliases)


def parse_reference_model(payload: Any) -> ReferenceEditorModel:
    """Parse a reference editor payload into a :class:`ReferenceEditorModel`.

    Supports both direct fields and reference data nested under a
    ``reference``/``changes`` object, plus common camelCase and snake_case
    aliases used by frontend forms.
    """
    if isinstance(payload, ReferenceEditorModel):
        return payload
    if isinstance(payload, str):
        return ReferenceEditorModel(reference_url=payload)
    if not isinstance(payload, Mapping):
        raise ReferenceMappingError(
            "Reference editor payload must be a mapping."
        )

    sources: list[Mapping[str, Any]] = []
    for key in _NESTED_REFERENCE_KEYS:
        nested = payload.get(key)
        if isinstance(nested, Mapping):
            if any(
                _has_any_alias(nested, aliases)
                for aliases in (
                    _URL_FIELD_ALIASES,
                    _TITLE_FIELD_ALIASES,
                    _DATE_FIELD_ALIASES,
                )
            ):
                sources.append(nested)
    sources.append(payload)

    reference_url = None
    source_title = None
    retrieval_date = None
    language = DEFAULT_SOURCE_TITLE_LANGUAGE
    for source in sources:
        if reference_url is None:
            reference_url = _lookup_alias(source, _URL_FIELD_ALIASES)
        if source_title is None:
            source_title = _lookup_alias(source, _TITLE_FIELD_ALIASES)
        if retrieval_date is None:
            retrieval_date = _lookup_alias(source, _DATE_FIELD_ALIASES)
        source_language = _lookup_alias(source, _LANGUAGE_FIELD_ALIASES)
        if source_language is not None:
            language = source_language

    return ReferenceEditorModel(
        reference_url=reference_url,
        source_title=source_title,
        retrieval_date=retrieval_date,
        language=language,
    )


def _validate_reference_url(reference_url: Any) -> str:
    if reference_url is None:
        raise ReferenceMappingError("Reference URL is required.")
    if not isinstance(reference_url, str):
        raise ReferenceMappingError("Reference URL must be a string.")
    value = reference_url.strip()
    if not value:
        raise ReferenceMappingError("Reference URL is required.")
    parsed = urlsplit(value)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ReferenceMappingError(
            "Reference URL must be a valid http(s) URL."
        )
    return value


def _validate_title_language(language: Any) -> str:
    if not isinstance(language, str) or not language.strip():
        raise ReferenceMappingError(
            "Source title language must be a non-empty string."
        )
    return language.strip()


def build_reference_url_snak(reference_url: Any) -> dict[str, Any]:
    """Build a Wikibase snak for a reference URL (P854)."""
    value = _validate_reference_url(reference_url)
    return {
        "snaktype": "value",
        "property": REFERENCE_URL_PROPERTY,
        "datavalue": {
            "value": value,
            "type": DATAVALUE_STRING,
        },
    }


def build_source_title_snak(
    source_title: Any,
    language: Any = DEFAULT_SOURCE_TITLE_LANGUAGE,
) -> Optional[dict[str, Any]]:
    """Build a monolingual-text snak for an optional source title (P1476)."""
    title_language = language
    if isinstance(source_title, Mapping):
        text = (
            source_title.get("text")
            if "text" in source_title
            else source_title.get("value")
        )
        if source_title.get("language") is not None:
            title_language = source_title["language"]
        source_title = text
    if source_title is None:
        return None
    if not isinstance(source_title, str):
        raise ReferenceMappingError("Source title must be a string.")
    text = source_title.strip()
    if not text:
        return None
    title_language = _validate_title_language(title_language)
    return {
        "snaktype": "value",
        "property": SOURCE_TITLE_PROPERTY,
        "datavalue": {
            "value": {
                "text": text,
                "language": title_language,
            },
            "type": DATAVALUE_MONOLINGUALTEXT,
        },
    }


def _coerce_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool):
        raise ReferenceMappingError(f"{field_name} must be an integer.")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    raise ReferenceMappingError(f"{field_name} must be an integer.")


def _parse_date_string(value: str) -> ParsedReferenceDate:
    text = value.strip()
    if not text:
        raise ReferenceMappingError("Retrieval date is invalid.")
    normalized = text.replace("/", "-")
    datetime_prefix = _DATETIME_PREFIX_PATTERN.match(normalized)
    if datetime_prefix:
        normalized = datetime_prefix.group("date")

    match = _DAY_PATTERN.fullmatch(normalized)
    if match:
        try:
            parsed = dt.date(
                int(match.group("year")),
                int(match.group("month")),
                int(match.group("day")),
            )
        except ValueError as exc:
            raise ReferenceMappingError(
                f"Retrieval date is invalid: {value}."
            ) from exc
        return ParsedReferenceDate(
            year=parsed.year,
            month=parsed.month,
            day=parsed.day,
            precision=PRECISION_DAY,
        )

    match = _MONTH_PATTERN.fullmatch(normalized)
    if match:
        year = int(match.group("year"))
        month = int(match.group("month"))
        if year < 1 or not 1 <= month <= 12:
            raise ReferenceMappingError(
                f"Retrieval date is invalid: {value}."
            )
        return ParsedReferenceDate(
            year=year,
            month=month,
            day=0,
            precision=PRECISION_MONTH,
        )

    match = _YEAR_PATTERN.fullmatch(normalized)
    if match:
        year = int(match.group("year"))
        if year < 1:
            raise ReferenceMappingError(
                f"Retrieval date is invalid: {value}."
            )
        return ParsedReferenceDate(
            year=year,
            month=0,
            day=0,
            precision=PRECISION_YEAR,
        )

    raise ReferenceMappingError(f"Retrieval date is invalid: {value}.")


def _parse_reference_date(value: Any) -> ParsedReferenceDate:
    if isinstance(value, dt.datetime):
        return ParsedReferenceDate(
            year=value.year,
            month=value.month,
            day=value.day,
            precision=PRECISION_DAY,
        )
    if isinstance(value, dt.date):
        return ParsedReferenceDate(
            year=value.year,
            month=value.month,
            day=value.day,
            precision=PRECISION_DAY,
        )
    if isinstance(value, str):
        return _parse_date_string(value)
    if isinstance(value, Mapping):
        if "date" in value:
            return _parse_reference_date(value["date"])
        if "time" in value:
            time_value = value["time"]
            if isinstance(time_value, str) and re.match(
                r"^[+-]?\d{4,}-\d{2}-\d{2}T",
                time_value,
            ):
                time_value = time_value.lstrip("+")[:10]
            return _parse_reference_date(time_value)
        if "year" in value:
            year = _coerce_int(value["year"], "year")
            month_value = value.get("month")
            day_value = value.get("day")
            if day_value is not None:
                month = _coerce_int(
                    month_value if month_value is not None else 0,
                    "month",
                )
                day = _coerce_int(day_value, "day")
                try:
                    parsed = dt.date(year, month, day)
                except ValueError as exc:
                    raise ReferenceMappingError(
                        "Retrieval date is invalid."
                    ) from exc
                return ParsedReferenceDate(
                    year=parsed.year,
                    month=parsed.month,
                    day=parsed.day,
                    precision=PRECISION_DAY,
                )
            if month_value is not None:
                month = _coerce_int(month_value, "month")
                if year < 1 or not 1 <= month <= 12:
                    raise ReferenceMappingError(
                        "Retrieval date is invalid."
                    )
                return ParsedReferenceDate(
                    year=year,
                    month=month,
                    day=0,
                    precision=PRECISION_MONTH,
                )
            if year < 1:
                raise ReferenceMappingError("Retrieval date is invalid.")
            return ParsedReferenceDate(
                year=year,
                month=0,
                day=0,
                precision=PRECISION_YEAR,
            )
    raise ReferenceMappingError("Retrieval date is invalid.")


def _apply_requested_precision(
    parsed: ParsedReferenceDate,
    precision: Optional[int],
) -> ParsedReferenceDate:
    if precision is None:
        return parsed
    if isinstance(precision, bool) or not isinstance(precision, int):
        raise ReferenceMappingError("Date precision must be an integer.")
    if precision not in SUPPORTED_DATE_PRECISIONS:
        raise ReferenceMappingError(
            "Unsupported retrieval date precision."
        )
    if precision > parsed.precision:
        raise ReferenceMappingError(
            "Retrieval date does not include enough detail for the "
            "requested precision."
        )
    month = parsed.month if precision >= PRECISION_MONTH else 0
    day = parsed.day if precision >= PRECISION_DAY else 0
    return ParsedReferenceDate(
        year=parsed.year,
        month=month,
        day=day,
        precision=precision,
    )


def build_wikibase_time_value(
    retrieval_date: Any,
    *,
    precision: Optional[int] = None,
) -> dict[str, Any]:
    """Convert a retrieval date into a Wikibase time datavalue object."""
    explicit_precision = precision
    if isinstance(retrieval_date, Mapping) and precision is None:
        if "precision" in retrieval_date:
            explicit_precision = retrieval_date.get("precision")
    parsed = _parse_reference_date(retrieval_date)
    parsed = _apply_requested_precision(parsed, explicit_precision)
    time_string = (
        f"+{parsed.year:04d}-{parsed.month:02d}-{parsed.day:02d}"
        "T00:00:00Z"
    )
    return {
        "time": time_string,
        "timezone": 0,
        "before": 0,
        "after": 0,
        "precision": parsed.precision,
        "calendarmodel": GREGORIAN_CALENDAR_MODEL,
    }


def build_retrieval_date_snak(
    retrieval_date: Any,
    *,
    precision: Optional[int] = None,
) -> Optional[dict[str, Any]]:
    """Build a time snak for an optional retrieval date (P813)."""
    if retrieval_date is None:
        return None
    if isinstance(retrieval_date, str) and not retrieval_date.strip():
        return None
    time_value = build_wikibase_time_value(
        retrieval_date,
        precision=precision,
    )
    return {
        "snaktype": "value",
        "property": RETRIEVAL_DATE_PROPERTY,
        "datavalue": {
            "value": time_value,
            "type": DATAVALUE_TIME,
        },
    }


def _build_model_from_arguments(
    reference: Any,
    reference_url: Any,
    source_title: Any,
    retrieval_date: Any,
    url: Any,
    title: Any,
    retrieved: Any,
    language: Optional[str],
) -> ReferenceEditorModel:
    if reference is not None:
        model = parse_reference_model(reference)
        url_override = (
            reference_url if reference_url is not None
            else url if url is not None
            else _UNSET
        )
        title_override = (
            source_title if source_title is not None
            else title if title is not None
            else _UNSET
        )
        date_override = (
            retrieval_date if retrieval_date is not None
            else retrieved if retrieved is not None
            else _UNSET
        )
        resolved_url: Any = (
            model.reference_url
            if url_override is _UNSET else url_override
        )
        resolved_title: Any = (
            model.source_title
            if title_override is _UNSET else title_override
        )
        resolved_date: Any = (
            model.retrieval_date
            if date_override is _UNSET else date_override
        )
        return ReferenceEditorModel(
            reference_url=resolved_url,
            source_title=resolved_title,
            retrieval_date=resolved_date,
            language=(
                model.language if language is None else language
            ),
        )

    resolved_url = reference_url if reference_url is not None else url
    resolved_title = source_title if source_title is not None else title
    resolved_date = (
        retrieval_date if retrieval_date is not None else retrieved
    )
    return ReferenceEditorModel(
        reference_url=resolved_url,
        source_title=resolved_title,
        retrieval_date=resolved_date,
        language=(
            DEFAULT_SOURCE_TITLE_LANGUAGE if language is None else language
        ),
    )


def build_reference_snaks(
    reference: Any = None,
    *,
    reference_url: Any = None,
    source_title: Any = None,
    retrieval_date: Any = None,
    url: Any = None,
    title: Any = None,
    retrieved: Any = None,
    language: Optional[str] = None,
) -> dict[str, list[dict[str, Any]]]:
    """Map reference editor values to Wikibase ``snaks`` entries.

    The reference URL is required. The source title and retrieval date are
    optional and omitted from the result when missing or blank.
    """
    model = _build_model_from_arguments(
        reference,
        reference_url,
        source_title,
        retrieval_date,
        url,
        title,
        retrieved,
        language,
    )
    snaks: dict[str, list[dict[str, Any]]] = {
        REFERENCE_URL_PROPERTY: [
            build_reference_url_snak(model.reference_url)
        ],
    }
    title_snak = build_source_title_snak(
        model.source_title,
        model.language,
    )
    if title_snak is not None:
        snaks[SOURCE_TITLE_PROPERTY] = [title_snak]
    date_snak = build_retrieval_date_snak(model.retrieval_date)
    if date_snak is not None:
        snaks[RETRIEVAL_DATE_PROPERTY] = [date_snak]
    return snaks


def build_wikibase_reference(
    reference: Any = None,
    *,
    reference_url: Any = None,
    source_title: Any = None,
    retrieval_date: Any = None,
    url: Any = None,
    title: Any = None,
    retrieved: Any = None,
    language: Optional[str] = None,
) -> dict[str, Any]:
    """Build a complete Wikibase reference object with ``snaks-order``."""
    snaks = build_reference_snaks(
        reference,
        reference_url=reference_url,
        source_title=source_title,
        retrieval_date=retrieval_date,
        url=url,
        title=title,
        retrieved=retrieved,
        language=language,
    )
    return {
        "snaks": snaks,
        "snaks-order": list(snaks),
    }


def build_reference_snak_list(
    reference: Any = None,
    **kwargs: Any,
) -> list[dict[str, Any]]:
    """Return the mapped snaks as a flat list."""
    snaks = build_reference_snaks(reference, **kwargs)
    return [
        snak
        for property_snaks in snaks.values()
        for snak in property_snaks
    ]


# Common descriptive aliases for callers and integration code.
map_reference_to_snaks = build_reference_snaks
map_reference_to_wikibase_reference = build_wikibase_reference
build_reference = build_wikibase_reference
reference_to_snaks = build_reference_snaks
reference_to_wikibase_reference = build_wikibase_reference
format_wikibase_time = build_wikibase_time_value
build_reference_time_value = build_wikibase_time_value
