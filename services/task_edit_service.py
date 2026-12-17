"""Security checks and validation for inline task edit requests."""

import re
import secrets
import time
from collections.abc import Mapping
from typing import Any, Optional

from flask import has_request_context, session

from services.feature_flags import inline_editing_enabled, read_only_mode
from services.property_catalog import get_property, is_gap_open

CSRF_SESSION_KEY = "inline_edit_csrf"
BASELINE_SESSION_KEY = "inline_edit_baselines"
BASELINE_TTL_SECONDS = 3600
MAX_INLINE_EDIT_BASELINES = 100
QID_PATTERN = re.compile(r"^Q\d{1,19}$")
TASK_TYPE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def inline_edit_csrf_token() -> str:
    """Return the session-bound CSRF token used by inline edit requests."""
    token = session.get(CSRF_SESSION_KEY)
    if not isinstance(token, str) or not token:
        token = secrets.token_urlsafe(32)
        session[CSRF_SESSION_KEY] = token
    return token


def validate_inline_edit_csrf_token(submitted_token: Any) -> bool:
    """Return whether a submitted token matches the session CSRF token."""
    expected = session.get(CSRF_SESSION_KEY, "")
    if not isinstance(submitted_token, str) or not isinstance(expected, str):
        return False
    if not submitted_token or not expected:
        return False
    return secrets.compare_digest(submitted_token, expected)


def inline_edit_write_error() -> Optional[tuple[int, str]]:
    """Return an error status/message when inline edit writes are disabled."""
    if not inline_editing_enabled():
        return 403, "Inline editing is disabled."
    if read_only_mode():
        return 403, "Scout is in read-only mode; inline edits are disabled."
    return None


def validate_inline_edit_request(payload: Any) -> dict[str, Any]:
    """Validate the basic shape of an inline edit JSON request."""
    if not isinstance(payload, Mapping):
        raise ValueError("Invalid edit request.")
    qid = payload.get("qid")
    if not isinstance(qid, str) or not QID_PATTERN.fullmatch(qid.strip()):
        raise ValueError("Invalid qid.")
    task_type = payload.get("taskType")
    if (
        not isinstance(task_type, str)
        or not TASK_TYPE_PATTERN.fullmatch(task_type.strip())
    ):
        raise ValueError("Invalid taskType.")
    changes = payload.get("changes", {})
    if changes is None:
        changes = {}
    if not isinstance(changes, Mapping):
        raise ValueError("Invalid edit changes.")
    return {
        "qid": qid.strip(),
        "taskType": task_type.strip(),
        "changes": dict(changes),
        "baseRevision": normalize_base_revision(
            payload.get("baseRevision", payload.get("base_revision"))
        ),
    }


def normalize_base_revision(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int) and value > 0:
        return value
    if isinstance(value, str) and value.strip().isdigit():
        revision = int(value.strip())
        return revision if revision > 0 else None
    return None


def entity_revision(entity: Any) -> Optional[int]:
    if not isinstance(entity, Mapping):
        return None
    return normalize_base_revision(
        entity.get("lastrevid", entity.get("last_revid"))
    )


def _claim_value(statement: Mapping[str, Any]) -> str:
    snak = statement.get("mainsnak") or {}
    if not isinstance(snak, Mapping):
        snak = {}
    datavalue = snak.get("datavalue") or {}
    if not isinstance(datavalue, Mapping):
        datavalue = {}
    value = datavalue.get("value")
    if isinstance(value, Mapping):
        for key in ("id", "time", "text", "amount", "latitude"):
            if key in value:
                value = value[key]
                break
    if isinstance(value, (list, tuple)):
        value = ",".join(str(item) for item in value)
    if value is None:
        value = snak.get("datavalue") or snak.get("property") or ""
    return str(value)


def relevant_state(
    task_type: str,
    entity: Any,
    language: Optional[str] = None,
) -> dict[str, Any]:
    source = entity if isinstance(entity, Mapping) else {}
    prop = get_property(task_type)
    if prop is None:
        return {"gapOpen": True, "kind": "unknown", "property": None}

    kind = prop.generation.kind
    property_id = prop.generation.property_id
    state: dict[str, Any] = {
        "gapOpen": is_gap_open(task_type, dict(source), language),
        "kind": kind,
        "property": property_id,
    }
    if kind == "missing_description":
        code = prop.generation.gap_language(language)
        descriptions = source.get("descriptions") or {}
        value = (descriptions.get(code) or {}).get("value") if code else None
        state["description"] = str(value or "").strip()
        return state

    claims = source.get("claims") or {}
    statements = claims.get(property_id or "", []) or []
    state["statements"] = sorted(
        (
            {
                "id": str(statement.get("id") or ""),
                "value": _claim_value(statement),
                "references": len(statement.get("references") or []),
            }
            for statement in statements
            if isinstance(statement, Mapping)
        ),
        key=lambda item: (item["id"], item["value"], item["references"]),
    )
    return state


def _baseline_key(qid: str, task_type: str) -> str:
    return f"{qid}:{task_type}"


def _prune_baselines(baselines: dict[str, Any]) -> dict[str, Any]:
    now = time.time()
    fresh: dict[str, Any] = {}
    for key, value in baselines.items():
        if not isinstance(value, dict):
            continue
        try:
            captured_at = float(value.get("capturedAt", 0))
        except (TypeError, ValueError):
            continue
        if now - captured_at <= BASELINE_TTL_SECONDS:
            fresh[key] = value
    if len(fresh) > MAX_INLINE_EDIT_BASELINES:
        keep = set(sorted(
            fresh,
            key=lambda key: float(fresh[key]["capturedAt"]),
        )[-MAX_INLINE_EDIT_BASELINES:])
        fresh = {key: value for key, value in fresh.items() if key in keep}
    return fresh


def remember_inline_edit_baseline(
    qid: str,
    task_type: str,
    entity: Any,
    language: Optional[str] = None,
) -> Optional[int]:
    revision = entity_revision(entity)
    if revision is None or not has_request_context():
        return None
    baselines = session.get(BASELINE_SESSION_KEY)
    if not isinstance(baselines, dict):
        baselines = {}
    now = time.time()
    baselines = _prune_baselines(baselines)
    baselines[_baseline_key(qid, task_type)] = {
        "revision": revision,
        "state": relevant_state(task_type, entity, language),
        "capturedAt": now,
    }
    session[BASELINE_SESSION_KEY] = _prune_baselines(baselines)
    return revision


def remember_inline_edit_baselines(entries: Any) -> None:
    if not has_request_context() or not isinstance(entries, Mapping):
        return
    baselines = session.get(BASELINE_SESSION_KEY)
    if not isinstance(baselines, dict):
        baselines = {}
    baselines = _prune_baselines(baselines)
    now = time.time()
    for key, entry in entries.items():
        if not isinstance(key, str) or not isinstance(entry, Mapping):
            continue
        revision = normalize_base_revision(entry.get("revision"))
        if revision is None:
            continue
        baselines[key] = {
            "revision": revision,
            "state": entry.get("state"),
            "capturedAt": now,
        }
    session[BASELINE_SESSION_KEY] = _prune_baselines(baselines)


def get_inline_edit_baseline(qid: str, task_type: str) -> Optional[dict[str, Any]]:
    if not has_request_context():
        return None
    baselines = session.get(BASELINE_SESSION_KEY)
    if not isinstance(baselines, dict):
        return None
    baseline = baselines.get(_baseline_key(qid, task_type))
    if not isinstance(baseline, dict):
        return None
    try:
        if time.time() - float(baseline.get("capturedAt", 0)) > BASELINE_TTL_SECONDS:
            return None
    except (TypeError, ValueError):
        return None
    revision = normalize_base_revision(baseline.get("revision"))
    if revision is None:
        return None
    return {
        "revision": revision,
        "state": baseline.get("state"),
        "source": "session",
    }


def resolve_inline_edit_baseline(edit: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    revision = normalize_base_revision(edit.get("baseRevision"))
    if revision is not None:
        return {"revision": revision, "state": None, "source": "request"}
    return get_inline_edit_baseline(edit["qid"], edit["taskType"])


def _localized_value(values: Any, codes: tuple[Optional[str], ...]) -> tuple[str, Optional[str]]:
    if not isinstance(values, Mapping):
        return "", None
    for code in codes:
        if not code:
            continue
        value = (values.get(code) or {}).get("value")
        if value and str(value).strip():
            return str(value).strip(), code
    return "", None


def latest_task_summary(
    edit: Mapping[str, Any],
    entity: Any,
    language: Optional[str] = None,
) -> dict[str, Any]:
    source = entity if isinstance(entity, Mapping) else {}
    qid = edit["qid"]
    label, label_code = _localized_value(
        source.get("labels"), (language, "mul", "en")
    )
    description, _ = _localized_value(
        source.get("descriptions"), (language, "mul", "en")
    )
    prop = get_property(edit["taskType"])
    return {
        "qid": qid,
        "taskType": edit["taskType"],
        "label": label or qid,
        "labelLanguage": label_code,
        "description": description,
        "property": prop.property_id if prop else None,
        "wikidataUrl": f"https://www.wikidata.org/wiki/{qid}",
    }


def detect_edit_conflict(
    edit: Mapping[str, Any],
    entity: Any,
    baseline: Optional[Mapping[str, Any]],
    language: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    current_revision = entity_revision(entity)
    base_revision = (
        normalize_base_revision(baseline.get("revision")) if baseline else None
    )
    if (
        current_revision is None
        or base_revision is None
        or current_revision == base_revision
    ):
        return None

    current_state = relevant_state(edit["taskType"], entity, language)
    base_state = baseline.get("state") if baseline else None
    if isinstance(base_state, dict) and base_state == current_state:
        return None

    if not current_state.get("gapOpen", True):
        status = "already_resolved"
        error = "This task was already resolved on Wikidata while you were editing."
        changes = ["target_resolved"]
    else:
        status = "conflict"
        error = (
            "Wikidata changed while you were editing. "
            "Reload the latest information before saving."
        )
        changes = (
            ["target_state_changed"]
            if isinstance(base_state, dict)
            else ["revision_mismatch"]
        )

    prop = get_property(edit["taskType"])
    target = {
        "taskType": edit["taskType"],
        "kind": current_state.get("kind"),
        "property": current_state.get("property"),
        "language": (
            prop.generation.gap_language(language)
            if prop and current_state.get("kind") == "missing_description"
            else None
        ),
    }
    return {
        "status": status,
        "code": "edit_conflict",
        "conflict": True,
        "error": error,
        "qid": edit["qid"],
        "taskType": edit["taskType"],
        "baseRevision": base_revision,
        "currentRevision": current_revision,
        "relevantChanges": changes,
        "target": target,
        "task": latest_task_summary(edit, entity, language),
        "entity": dict(entity) if isinstance(entity, Mapping) else {},
    }
