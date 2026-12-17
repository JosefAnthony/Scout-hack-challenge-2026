import inspect
import logging
import re
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any, Optional

import requests
from flask import (
    Blueprint,
    Response,
    current_app,
    has_app_context,
    jsonify,
    request,
    session,
)
from flask.typing import ResponseReturnValue

from database.campaigns import CampaignDataError
from services.campaigns import (
    filter_campaigns,
    get_campaign_activity_window,
    get_campaigns,
    get_editor_campaign_activity,
)
from services.campaign_analytics import record_campaign_task_open
from services.country_service import get_countries, resolve_country
from services.edit_analytics import EditAnalyticsError, record_edit_event
from services import task_edit_service as task_edit_service_module
from services.task_edit_service import (
    InlineEditError,
    TaskEditService,
    apply_inline_edit,
    inline_edit_write_error_response,
    validate_inline_edit_csrf_token,
    validate_inline_edit_request,
)
from services.campaign_dates import campaign_schedule_status
from services.property_catalog import topic_metadata, validate_selection
from services.sparql_builder import QUERY_LIMIT
from services.task_schema import TaskSchemaError, validate_tasks
from services.task_search import search_tasks
from services.cache_service import (
    SEARCH_TTL_SECONDS,
    VALID_DIFFICULTIES,
    count_pool_tasks,
    get_cached_search,
    get_combo_state,
    get_pool_page,
    make_direct_search_key,
    make_search_key,
    mark_resolved,
    queue_refresh,
    save_search,
)
from services.validation_service import filter_open_tasks
from services.visit_service import record_visit
from utils.fetcher import FetchError, run_query  # noqa: F401 (kept for callers/mocks)
from utils.wikidata_api import WikidataApiError, get_entities

logger = logging.getLogger(__name__)

task_routes = Blueprint('tasks', __name__)

DEFAULT_LIMIT = 20
MAX_LIMIT = 20
VALID_TASK_SORTS = {"difficulty", "freshness", "title"}
TASK_DIFFICULTY_ORDER = {
    "beginner": 0,
    "intermediate": 1,
    "general": 2,
}

TaskRecord = dict[str, Any]


# ================= HELPERS =================
def _parse_paging() -> tuple[int, Optional[int]]:

    try:
        limit = int(request.args.get('limit', DEFAULT_LIMIT))
        raw_cursor = request.args.get('cursor')
    except ValueError:
        raise ValueError("limit and cursor must be integers")

    if limit < 1 or limit > MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_LIMIT}")

    if raw_cursor is None or raw_cursor in ("", "null"):
        cursor = None
    else:
        try:
            cursor = int(raw_cursor)
        except ValueError:
            raise ValueError("cursor must be an integer")

    if cursor is not None and cursor < 0:
        raise ValueError("cursor must be 0 or greater")

    return limit, cursor


def _json_response(
    payload: Any,
    cache_status: Optional[str] = None,
) -> Response:
    response = jsonify(payload)
    if cache_status:
        response.headers["X-Scout-Cache"] = cache_status
    return response


def _query_wikidata(
    resolved: Mapping[str, str],
    topic: str,
    task_type: str,
    limit: int,
) -> list[TaskRecord]:
    """Fetch the requested batch directly from WDQS for interactive searches."""
    return search_tasks(resolved, topic, task_type, limit)


def _stable_task_key(task: Mapping[str, Any]) -> tuple[str, str, str]:
    return (
        str(task.get("qid") or "").strip().casefold(),
        str(task.get("taskType") or "").strip().casefold(),
        str(task.get("id") or ""),
    )


def _task_fetched_at(task: Mapping[str, Any]) -> Optional[datetime]:
    value = task.get("fetchedAt")
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    try:
        return parsed.astimezone(timezone.utc)
    except (OverflowError, ValueError):
        return None


def _sort_tasks(tasks: list[TaskRecord], sort_by: str) -> list[TaskRecord]:
    if sort_by == "title":
        def title_key(task):
            title = task.get("label")
            has_title = isinstance(title, str) and bool(title.strip())
            return (
                0 if has_title else 1,
                title.strip().casefold() if has_title else "",
                _stable_task_key(task),
            )

        return sorted(tasks, key=title_key)

    if sort_by == "difficulty":
        def difficulty_key(task):
            difficulty = task.get("difficulty")
            has_difficulty = isinstance(difficulty, str) and bool(difficulty.strip())
            difficulty = difficulty.strip().casefold() if has_difficulty else ""
            if difficulty in TASK_DIFFICULTY_ORDER:
                return (
                    0,
                    TASK_DIFFICULTY_ORDER[difficulty],
                    "",
                    _stable_task_key(task),
                )
            return (
                1 if has_difficulty else 2,
                0,
                difficulty,
                _stable_task_key(task),
            )

        return sorted(tasks, key=difficulty_key)

    if sort_by == "freshness":
        def freshness_key(task):
            fetched_at = _task_fetched_at(task)
            if fetched_at is None:
                return (1, 0, _stable_task_key(task))
            timestamp = (
                fetched_at.toordinal() * 86_400_000_000
                + fetched_at.hour * 3_600_000_000
                + fetched_at.minute * 60_000_000
                + fetched_at.second * 1_000_000
                + fetched_at.microsecond
            )
            return (0, -timestamp, _stable_task_key(task))

        return sorted(tasks, key=freshness_key)

    return tasks


# ================= LIST COUNTRIES =================
@task_routes.route('/countries', methods=['GET'])
def list_countries() -> ResponseReturnValue:
    """Serve the cached country list; the scheduled job refreshes it."""
    try:
        return jsonify(get_countries(include_regions=True))
    except Exception as e:
        logger.exception("Failed to list countries")
        return jsonify({"error": "Failed to list countries"}), 500


@task_routes.route('/topics', methods=['GET'])
def list_topics() -> ResponseReturnValue:
    """Expose topic selector metadata directly from the property catalog."""
    return jsonify(topic_metadata())


@task_routes.route('/entities/<qid>', methods=['GET'])
def get_task_entity(qid: str) -> ResponseReturnValue:
    """Fetch current Wikidata entity data needed by inline task editors."""
    if not re.fullmatch(r"Q\d{1,19}", qid):
        return jsonify({"error": "Invalid Wikidata item ID."}), 400
    try:
        entities = get_entities([qid])
    except WikidataApiError as exc:
        logger.warning("Could not load entity %s for task editor: %s", qid, exc)
        return jsonify({
            "error": "Could not load current Wikidata data. Please try again."
        }), 502
    entity = entities.get(qid)
    if entity is None:
        return jsonify({
            "error": "Wikidata data is unavailable for this item."
        }), 404
    response = jsonify({"qid": qid, "entity": entity})
    response.headers["Cache-Control"] = "private, no-store"
    return response


# ================= NORMAL TASK GENERATOR =================
@task_routes.route('/', methods=['GET'])
@task_routes.route('', methods=['GET'])
def get_tasks() -> ResponseReturnValue:

    country = request.args.get('country', 'all')
    topic = request.args.get('topic', 'all')
    task_type = request.args.get('type', 'any')
    difficulty = request.args.get('difficulty')
    sort_by = request.args.get('sort', '')
    live = request.args.get('live', '0').lower() in ('1', 'true')
    want_meta = request.args.get('meta', '0').lower() in ('1', 'true')

    try:

        limit, cursor = _parse_paging()

        if difficulty and difficulty not in VALID_DIFFICULTIES:
            raise ValueError(
                f"Unknown difficulty: '{difficulty}'. "
                f"Supported: {', '.join(sorted(VALID_DIFFICULTIES))}"
            )
        if sort_by and sort_by not in VALID_TASK_SORTS:
            raise ValueError(
                f"Unknown sort: '{sort_by}'. "
                f"Supported: {', '.join(sorted(VALID_TASK_SORTS))}"
            )

        validate_selection(topic, task_type)

        resolved = resolve_country(country)

        if not resolved:
            raise ValueError(
                f"Unknown country or region: '{country}'. Use 'all', a country "
                "name or QID (e.g. 'nigeria', 'Q1033'), or a cached region "
                "name such as 'africa' or 'asia'."
            )

        country_name = resolved["name"]
        broad_filter = resolved["qid"] == "ALL" or topic == "all" or task_type == "any"
        combo_key = make_search_key(country_name, topic, task_type)
        direct_cache_key = make_direct_search_key(
            country_name, topic, task_type, difficulty, limit
        )

        # Finder requests query Wikidata immediately. The local pool remains a
        # fallback for pagination and for temporary WDQS/API failures.
        page = None
        direct_error = None
        direct_cache_hit = False
        if cursor is None:
            cached_page = get_cached_search(
                direct_cache_key,
                max_age_seconds=SEARCH_TTL_SECONDS,
            )
            if isinstance(cached_page, list) and all(
                isinstance(task, dict) for task in cached_page
            ):
                page = cached_page
                direct_cache_hit = True
                logger.info(
                    "Served direct search from cache: %s | %s | %s",
                    country_name, topic, task_type,
                )
            else:
                try:
                    page = _query_wikidata(resolved, topic, task_type, limit)
                    logger.info(
                        "Queried Wikidata directly: %s | %s | %s",
                        country_name, topic, task_type,
                    )
                except TaskSchemaError:
                    raise
                except (FetchError, ValueError) as exc:
                    direct_error = exc
                    logger.warning("Direct Wikidata query failed: %s", exc)

        if page is None:
            page = get_pool_page(
                combo_key,
                cursor,
                limit,
                difficulty=difficulty,
            )
            if not page and cursor is None:
                queue_refresh(combo_key)

        def apply_difficulty(raw_page):
            if not difficulty:
                return raw_page
            return [t for t in raw_page if t["difficulty"] == difficulty]

        def page_cursor(raw_page):
            # Direct WDQS results are not persisted yet, so they do not have
            # the SQLite task ID used by keyset pagination.
            if direct_error is None and cursor is None:
                return None
            if len(raw_page) < limit:
                return None
            following = get_pool_page(
                combo_key,
                raw_page[-1]["id"],
                1,
                difficulty=difficulty,
            )
            return raw_page[-1]["id"] if following else None

        # Recheck the page against Wikidata before showing it (memoized).
        tasks = validate_tasks(
            apply_difficulty(page),
            context="Task finder result",
        )
        if tasks:
            open_tasks, resolved_keys = filter_open_tasks(tasks, memoized=True)
            if resolved_keys:
                mark_resolved(list(resolved_keys))
                page = get_pool_page(
                    combo_key,
                    cursor,
                    limit,
                    difficulty=difficulty,
                )
                tasks = apply_difficulty(page)
                tasks, more_resolved = filter_open_tasks(tasks, memoized=True)
                if more_resolved:
                    mark_resolved(list(more_resolved))
            else:
                tasks = open_tasks
        tasks = validate_tasks(tasks, context="Task finder result")

        next_cursor = page_cursor(page)
        if (
            cursor is None
            and direct_error is None
            and not direct_cache_hit
        ):
            save_search(direct_cache_key, tasks)
        tasks = _sort_tasks(tasks, sort_by)
        payload = {
            "tasks": tasks,
            "total": len(tasks) if direct_error is None and cursor is None
            else count_pool_tasks(combo_key, difficulty=difficulty),
            "limit": limit,
            "cursor": cursor,
            "nextCursor": next_cursor,
            "capped": False,
            "sampled": bool(broad_filter and resolved["qid"] == "ALL"),
            "discovering": bool(
                direct_error is not None or (not page and cursor is None)
            ),
        }
        status = (
            "hit"
            if direct_error is None and cursor is None
            else "queued" if live else "hit" if get_combo_state(combo_key) else "miss"
        )
        return _json_response(payload, status)

    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    except Exception as e:
        logger.exception("Task generation failed")
        return jsonify({"error": "Failed to fetch tasks"}), 500


# ================= INLINE TASK EDIT SUBMISSION =================
_DEFAULT_APPLY_INLINE_EDIT = apply_inline_edit


def get_task_edit_service() -> TaskEditService:
    """Resolve the edit service configured for the current application."""
    if has_app_context():
        configured = current_app.config.get("TASK_EDIT_SERVICE")
        if configured is not None:
            return configured
    return task_edit_service_module.get_task_edit_service()


def _task_edit_service_method(service: Any) -> Any:
    for name in (
        "apply_inline_edit",
        "apply_edit",
        "apply",
        "edit_task",
        "edit",
    ):
        method = getattr(service, name, None)
        if callable(method):
            return method
    if callable(service):
        return service
    raise TypeError(
        "Task edit service must provide an "
        "apply_inline_edit(edit, expected_label=None) method."
    )


def _invoke_task_edit_service(service: Any, edit: Mapping[str, Any]) -> Any:
    method = _task_edit_service_method(service)
    expected_label = edit.get("expectedLabel")
    try:
        parameters = list(inspect.signature(method).parameters.values())
    except (TypeError, ValueError):
        return method(edit, expected_label=expected_label)

    accepts_expected_label = any(
        parameter.name == "expected_label"
        or parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in parameters
    )
    if accepts_expected_label:
        return method(edit, expected_label=expected_label)

    positional = [
        parameter
        for parameter in parameters
        if parameter.kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
    ]
    if len(positional) >= 2:
        return method(edit, expected_label)
    return method(edit)


def _task_edit_success_payload(
    edit: Mapping[str, Any],
    result: Any,
) -> dict[str, Any]:
    status = "saved"
    qid = str(edit["qid"])
    task_type = str(edit["taskType"])

    if isinstance(result, Mapping):
        raw_status = result.get("status")
        raw_qid = result.get("qid")
        raw_task_type = result.get("taskType")
    elif result is not None:
        raw_status = getattr(result, "status", None)
        raw_qid = getattr(result, "qid", None)
        raw_task_type = getattr(result, "taskType", None)
        if raw_task_type is None:
            raw_task_type = getattr(result, "task_type", None)
    else:
        raw_status = raw_qid = raw_task_type = None

    if isinstance(raw_status, str) and raw_status.strip():
        status = raw_status.strip()
    if isinstance(raw_qid, str) and raw_qid.strip():
        qid = raw_qid.strip()
    if isinstance(raw_task_type, str) and raw_task_type.strip():
        task_type = raw_task_type.strip()

    return {
        "status": status,
        "qid": qid,
        "taskType": task_type,
    }


@task_routes.route('/edits', methods=['POST'])
def submit_task_edit() -> ResponseReturnValue:
    """Validate and accept an inline task edit write request."""
    write_error = inline_edit_write_error_response()
    if write_error is not None:
        status, message, code = write_error
        return jsonify({
            "error": message,
            "code": code,
            "outcome": "not_applied",
            "retryable": False,
        }), status

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({
            "error": "Invalid edit request.",
            "code": "invalid_request",
            "outcome": "not_applied",
            "retryable": False,
        }), 400

    submitted_token = (
        request.headers.get("X-CSRF-Token")
        or request.headers.get("X-CSRFToken")
        or payload.get("csrfToken")
        or payload.get("csrf_token")
        or ""
    )
    if not validate_inline_edit_csrf_token(submitted_token):
        return jsonify({
            "error": "Invalid or missing CSRF token.",
            "code": "invalid_csrf",
            "outcome": "not_applied",
            "retryable": False,
        }), 400

    try:
        edit = validate_inline_edit_request(payload)
        if apply_inline_edit is not _DEFAULT_APPLY_INLINE_EDIT:
            service: Any = apply_inline_edit
        else:
            service = get_task_edit_service()
        result = _invoke_task_edit_service(service, edit)
    except InlineEditError as exc:
        body = {
            "error": exc.message,
            "code": exc.code,
            "outcome": exc.outcome,
            "retryable": exc.retryable,
        }
        if exc.field_errors:
            body["fieldErrors"] = exc.field_errors
        if exc.field_error_codes:
            body["fieldErrorCodes"] = exc.field_error_codes
        return jsonify(body), exc.status_code
    except Exception:
        logger.exception("Inline task edit failed")
        return jsonify({
            "error": (
                "Could not confirm whether your changes were saved. "
                "Check the item on Wikidata before trying again."
            ),
            "code": "upstream_outcome_unknown",
            "outcome": "unknown",
            "retryable": False,
        }), 502

    return jsonify(_task_edit_success_payload(edit, result)), 200


# ================= EDIT FUNNEL ANALYTICS =================
@task_routes.route('/editor-events', methods=['POST'])
def record_editor_event() -> ResponseReturnValue:
    """Record one privacy-safe inline-editor funnel event."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Invalid edit analytics event."}), 400
    try:
        record_edit_event(payload)
    except EditAnalyticsError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        logger.exception("Could not record edit analytics event")
        return jsonify({"error": "Could not record edit analytics event"}), 500
    return '', 204


# ================= TRACK SCOUT TASK VISITS =================
@task_routes.route('/visits', methods=['POST'])
def track_visit() -> ResponseReturnValue:
    user = session.get('user')
    if not user:
        return '', 204

    payload = request.get_json(silent=True) or {}
    qid = payload.get('qid')
    campaign_id = payload.get('campaign_id')
    if (
        not isinstance(qid, str)
        or not qid.startswith('Q')
        or not qid[1:].isdigit()
        or len(qid) > 20
    ):
        return jsonify({"error": "Invalid qid"}), 400
    if campaign_id is not None and (
        not isinstance(campaign_id, str)
        or not campaign_id.strip()
        or len(campaign_id) > 120
    ):
        return jsonify({"error": "Invalid campaign_id"}), 400

    try:
        record_visit(user["username"], qid)
    except Exception:
        logger.exception("Could not record Scout task visit")
        return jsonify({"error": "Could not record visit"}), 500

    if campaign_id is not None:
        try:
            if not record_campaign_task_open(campaign_id, qid):
                return jsonify({"error": "Invalid campaign task"}), 400
        except (CampaignDataError, ValueError):
            logger.exception("Could not record campaign task-open analytics")
            return jsonify({"error": "Could not record campaign task open"}), 500

    return '', 204


# ================= LIST CAMPAIGNS =================
@task_routes.route('/campaigns', methods=['GET'])
def list_campaigns() -> ResponseReturnValue:
    campaigns = get_campaigns()
    try:
        campaigns = filter_campaigns(
            campaigns,
            request.args.get("topic"),
            request.args.get("scope"),
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    for campaign in campaigns:
        campaign["schedule_status"] = campaign_schedule_status(
            campaign.get("start_date"),
            campaign.get("end_date"),
        )
    user = session.get("user") or {}
    username = user.get("username")
    if not username:
        return jsonify(campaigns)

    window = get_campaign_activity_window()
    try:
        activity = get_editor_campaign_activity(username, campaigns)
        activity_by_campaign = activity["campaigns"]
        window = activity
    except (CampaignDataError, requests.RequestException):
        logger.exception("Could not load signed-in campaign activity")
        activity_by_campaign = {
            campaign["id"]: {
                "available": False,
                "opened_tasks": None,
                "completed_tasks": None,
                "truncated": False,
            }
            for campaign in campaigns
        }

    for campaign in campaigns:
        campaign["activity"] = {
            "window_days": window["window_days"],
            "period_start": window["period_start"],
            "period_end": window["period_end"],
            **activity_by_campaign[campaign["id"]],
        }

    response = jsonify(campaigns)
    response.headers["Cache-Control"] = "private, no-store"
    return response


# ================= RUN CAMPAIGN =================
@task_routes.route('/campaign/<campaign_id>', methods=['GET'])
def run_campaign(campaign_id: str) -> ResponseReturnValue:

    try:

        campaigns = get_campaigns()
        campaign = next((c for c in campaigns if c["id"] == campaign_id), None)

        if not campaign:
            return jsonify({"error": "Campaign not found"}), 404

        resolved = resolve_country(campaign["country"])

        if not resolved:
            return jsonify({"error": "Campaign country could not be resolved"}), 500

        all_tasks = []
        seen = set()

        for task_type in campaign["task_types"]:

            combo_key = make_search_key(
                resolved["name"], campaign["topic"], task_type
            )
            tasks = get_pool_page(combo_key, None, QUERY_LIMIT)

            if not tasks:
                queue_refresh(combo_key)

            for task in tasks:
                key = (task["qid"], task_type)
                if key not in seen:
                    seen.add(key)
                    all_tasks.append(task)

        return jsonify(all_tasks[:QUERY_LIMIT])

    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    except Exception as e:
        logger.exception("Campaign failed")
        return jsonify({"error": "Campaign failed"}), 500
