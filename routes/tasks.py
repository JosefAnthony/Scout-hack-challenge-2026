import logging
import re
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from flask import Blueprint, Response, jsonify, request, session
from flask.typing import ResponseReturnValue

from services.campaign_analytics import record_campaign_task_open
from services.campaigns import (
    filter_campaigns,
    get_campaign_activity_window,
    get_campaign_country_label,
    get_campaign_task_counts,
    get_campaigns,
    get_editor_campaign_activity,
)
from services.campaign_dates import campaign_schedule_status
from services.country_service import get_countries, resolve_country
from services.edit_analytics import EditAnalyticsError, record_edit_event
from services.property_catalog import (
    MAX_QUERY_LIMIT,
    QUERY_LIMIT,
    resolve_label_language,
    topic_metadata,
    validate_selection,
    validate_selection_multi,
)
from services.sparql_builder import build_query
from services.task_edit_service import (
    inline_edit_write_error,
    validate_inline_edit_csrf_token,
    validate_inline_edit_request,
)
from services.task_search import search_tasks, search_tasks_multi
from services.cache_service import (
    SEARCH_TTL_SECONDS,
    VALID_DIFFICULTIES,
    VALID_TASK_SORTS,
    count_pool_tasks,
    get_cached_search,
    get_combo_state,
    get_pool_page,
    get_sorted_pool_page,
    make_direct_search_key,
    make_search_key,
    mark_resolved,
    queue_refresh,
    save_search,
)
from services.validation_service import filter_open_tasks, localize_labels
from services.visit_service import record_visit
from utils.fetcher import FetchError, run_query  # noqa: F401 (kept for callers/mocks)
from utils.wikidata_api import WikidataApiError, get_entities

logger = logging.getLogger(__name__)

task_routes = Blueprint('tasks', __name__)

DIFFICULTY_ORDER = {"beginner": 0, "intermediate": 1, "general": 2}

TaskRecord = dict[str, Any]


# ================= HELPERS =================
def _parse_paging() -> tuple[int, Optional[int]]:

    try:
        limit = int(request.args.get('limit', QUERY_LIMIT))
        raw_cursor = request.args.get('cursor')
    except ValueError:
        raise ValueError("limit and cursor must be integers")

    if limit < 1 or limit > MAX_QUERY_LIMIT:
        raise ValueError(
            f"limit must be between 1 and {MAX_QUERY_LIMIT}"
        )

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


def _label_language() -> str:
    """Validated label language from ``?lang=``; unsupported -> default."""
    return resolve_label_language(request.args.get('lang'))


def _filter_open_tasks_with_metadata(tasks, **kwargs):
    try:
        return filter_open_tasks(
            tasks,
            return_metadata=True,
            **kwargs,
        )
    except TypeError as exc:
        if "return_metadata" not in str(exc):
            raise
        open_tasks, resolved = filter_open_tasks(tasks, **kwargs)
        return open_tasks, resolved, {
            "labelHydrationFallback": False,
            "gapValidationFallback": False,
        }


def _localize_labels_with_metadata(tasks, language):
    try:
        return localize_labels(
            tasks,
            language,
            return_metadata=True,
        )
    except TypeError as exc:
        if "return_metadata" not in str(exc):
            raise
        return localize_labels(tasks, language), {
            "labelHydrationFallback": False,
        }


def _query_wikidata(
    resolved: Mapping[str, Any],
    topic: str,
    task_type: str,
    limit: int,
    language: str,
) -> list[TaskRecord]:
    """Fetch the requested batch directly from WDQS for interactive searches."""
    task_types = [value for value in task_type.split(",") if value]
    if len(task_types) > 1:
        return search_tasks_multi(
            resolved,
            topic,
            task_types,
            limit,
            language=language,
        )
    return search_tasks(
        resolved,
        topic,
        task_type,
        limit,
        language=language,
    )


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
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    try:
        return parsed.astimezone(timezone.utc)
    except (OverflowError, ValueError):
        return None


def _sort_tasks(tasks: list[TaskRecord], sort_by: str) -> list[TaskRecord]:
    """Sort a live WDQS batch with the same rules as the cached pool."""
    if sort_by == "title":
        def title_key(task: Mapping[str, Any]) -> tuple[int, str, tuple[str, str, str]]:
            label = task.get("label")
            if isinstance(label, str) and label.strip():
                return (0, label.strip().casefold(), _stable_task_key(task))
            return (1, "", _stable_task_key(task))

        return sorted(tasks, key=title_key)

    if sort_by == "difficulty":
        def difficulty_key(
            task: Mapping[str, Any],
        ) -> tuple[int, int, str, tuple[str, str, str]]:
            value = task.get("difficulty")
            if isinstance(value, str) and value.strip():
                normalized = value.strip().casefold()
                if normalized in DIFFICULTY_ORDER:
                    return (0, DIFFICULTY_ORDER[normalized], "", _stable_task_key(task))
                return (1, 0, normalized, _stable_task_key(task))
            return (2, 0, "", _stable_task_key(task))

        return sorted(tasks, key=difficulty_key)

    if sort_by == "freshness":
        def freshness_key(task: Mapping[str, Any]) -> tuple[int, float, tuple[str, str, str]]:
            fetched_at = _task_fetched_at(task)
            if fetched_at is None:
                return (1, 0, _stable_task_key(task))
            return (0, -fetched_at.timestamp(), _stable_task_key(task))

        return sorted(tasks, key=freshness_key)

    return tasks


# ================= LIST COUNTRIES =================
@task_routes.route('/countries', methods=['GET'])
def list_countries() -> ResponseReturnValue:
    """Serve the cached country and region list; the scheduled job refreshes it."""
    try:
        return jsonify(get_countries(include_regions=True))
    except Exception as e:
        logger.exception("Failed to list countries")
        return jsonify({"error": "Failed to list countries"}), 500

# ================= SPARQL DIAGNOSTIC PREVIEW =================
@task_routes.route('/query-preview', methods=['GET'])
def preview_query():
    """Show a validated SPARQL query without executing it."""
    if not session.get('user'):
        return jsonify({"error": "Authentication required"}), 401

    country = request.args.get('country', 'all')
    topic = request.args.get('topic', 'all')
    task_type = request.args.get('type', 'any')

    try:
        validate_selection(topic, task_type)

        resolved = resolve_country(country)
        if not resolved:
            raise ValueError(f"Unknown country: '{country}'")

        limit = int(request.args.get('limit', QUERY_LIMIT))
        offset = int(request.args.get('offset', 0))

        query = build_query(
            resolved["qid"],
            topic,
            task_type,
            limit=limit,
            offset=offset,
        )

        return jsonify({
            "diagnostic": True,
            "message": "Preview only. This query has not been executed.",
            "query": query,
        })

    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

# ================= LIST TOPICS =================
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
    raw_task_type = request.args.get('type', 'any')
    difficulty = request.args.get('difficulty')
    sort_by = request.args.get('sort', '').strip()
    live = request.args.get('live', '0').lower() in ('1', 'true')
    want_meta = request.args.get('meta', '0').lower() in ('1', 'true')
    label_language = _label_language()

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

        task_types = list(dict.fromkeys(
            value.strip()
            for value in raw_task_type.split(',')
            if value.strip()
        ))
        validate_selection_multi(topic, task_types)
        task_type = ",".join(task_types)

        resolved = resolve_country(country)

        if not resolved:
            raise ValueError(
                f"Unknown country or region: '{country}'. Use 'all', a country "
                "name or QID (e.g. 'nigeria', 'Q1033'), or a cached region "
                "name such as 'africa' or 'asia'."
            )

        country_name = resolved["name"]
        broad_filter = resolved["qid"] == "ALL" or topic == "all" or "any" in task_types
        combo_key = make_search_key(country_name, topic, task_type)
        direct_cache_key = make_direct_search_key(
            country_name,
            topic,
            task_type,
            difficulty,
            limit,
            label_language,
        )

        # Finder requests query Wikidata directly. The local pool remains a
        # fallback for pagination and for temporary WDQS/API failures.
        page = None
        direct_error = None
        direct_cache_hit = False
        direct_output = False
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
                direct_output = True
                logger.info(
                    "Served direct search from cache: %s | %s | %s",
                    country_name, topic, task_type,
                )
            else:
                try:
                    page = _query_wikidata(
                        resolved, topic, task_type, limit, label_language
                    )
                    direct_output = True
                    logger.info(
                        "Queried Wikidata directly: %s | %s | %s",
                        country_name, topic, task_type,
                    )
                except (FetchError, ValueError) as exc:
                    direct_error = exc
                    logger.warning("Direct Wikidata query failed: %s", exc)

        if page is None:
            if sort_by:
                page = get_sorted_pool_page(
                    combo_key,
                    cursor or 0,
                    limit,
                    difficulty=difficulty,
                    sort=sort_by,
                )
            else:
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
        removed_for_cursor = 0
        tasks = apply_difficulty(page)
        validation_metadata = {
            "labelHydrationFallback": False,
            "gapValidationFallback": False,
        }
        second_metadata = dict(validation_metadata)
        if tasks:
            open_tasks, resolved_keys, validation_metadata = (
                _filter_open_tasks_with_metadata(
                    tasks, memoized=True, language=label_language
                )
            )
            if resolved_keys:
                mark_resolved(list(resolved_keys))
                if sort_by:
                    # The sorted page already excludes resolved rows, so keep
                    # the remaining tasks instead of refetching the offset.
                    tasks = open_tasks
                    removed_for_cursor = len(resolved_keys)
                else:
                    direct_output = False
                    page = get_pool_page(
                        combo_key,
                        cursor,
                        limit,
                        difficulty=difficulty,
                    )
                    tasks = apply_difficulty(page)
                    tasks, more_resolved, second_metadata = (
                        _filter_open_tasks_with_metadata(
                            tasks, memoized=True, language=label_language
                        )
                    )
                    if more_resolved:
                        mark_resolved(list(more_resolved))
            else:
                tasks = open_tasks

        fallback = {
            key: bool(
                validation_metadata.get(key)
                or second_metadata.get(key)
            )
            for key in ("labelHydrationFallback", "gapValidationFallback")
        }
        if (
            cursor is None
            and direct_error is None
            and direct_output
            and not direct_cache_hit
            and not any(fallback.values())
        ):
            save_search(direct_cache_key, tasks)

        if sort_by and direct_error is None and cursor is None:
            tasks = _sort_tasks(tasks, sort_by)

        total = (
            len(tasks)
            if direct_error is None and cursor is None
            else count_pool_tasks(combo_key, difficulty=difficulty)
        )

        if sort_by:
            if direct_error is None and cursor is None:
                next_cursor = None
            else:
                consumed = (
                    (cursor or 0) + len(page) - removed_for_cursor
                )
                next_cursor = (
                    consumed
                    if len(page) == limit and consumed < total
                    else None
                )
        else:
            next_cursor = page_cursor(page)

        payload = {
            "tasks": tasks,
            "fallback": fallback,
            "total": total,
            "limit": limit,
            "labelLanguage": label_language,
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
@task_routes.route('/edits', methods=['POST'])
def submit_task_edit() -> ResponseReturnValue:
    """Validate and accept an inline task edit write request."""
    write_error = inline_edit_write_error()
    if write_error is not None:
        status, message = write_error
        return jsonify({"error": message}), status

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Invalid edit request."}), 400

    submitted_token = (
        request.headers.get("X-CSRF-Token")
        or request.headers.get("X-CSRFToken")
        or payload.get("csrfToken")
        or payload.get("csrf_token")
        or ""
    )
    if not validate_inline_edit_csrf_token(submitted_token):
        return jsonify({"error": "Invalid or missing CSRF token."}), 400

    try:
        edit = validate_inline_edit_request(payload)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify({
        "status": "saved",
        "qid": edit["qid"],
        "taskType": edit["taskType"],
    }), 200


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
        except Exception:
            logger.exception("Could not record campaign task-open analytics")
            return jsonify({"error": "Could not record campaign task open"}), 500

    return '', 204


# ================= FETCH ENTITY WITH REVISION =================
@task_routes.route('/entity/<qid>', methods=['GET'])
def get_entity(qid: str) -> ResponseReturnValue:
    """Return Wikidata entity with revision info for the given QID.

    Used by the inline editor to capture the base revision before editing.
    """
    import re
    from utils.wikidata_api import get_entity_with_revision

    if not isinstance(qid, str) or not re.fullmatch(r"Q\d{1,19}", qid):
        return jsonify({"error": "Invalid Wikidata item ID"}), 400

    try:
        entity = get_entity_with_revision(qid)
    except Exception as exc:
        logger.exception("Failed to fetch entity %s: %s", qid, exc)
        return jsonify({"error": "Failed to fetch entity"}), 500

    if not entity:
        return jsonify({"error": "Entity not found"}), 404

    lastrevid = entity.get("lastrevid")
    return jsonify({
        "qid": qid,
        "lastrevid": lastrevid,
    })


# ================= EDIT TASK =================
@task_routes.route('/edit', methods=['POST'])
def edit_task() -> ResponseReturnValue:
    """Handle inline edit submission with conflict detection.

    Expects JSON with: qid, taskType, value, reference (optional), baseRevision (optional).
    Returns success or conflict error if the entity was modified since baseRevision.
    """
    import re
    from utils.wikidata_api import get_entities, WikidataApiError

    payload = request.get_json(silent=True) or {}
    qid = payload.get("qid")
    task_type = payload.get("taskType")
    value = payload.get("value")
    reference = payload.get("reference")
    base_revision = payload.get("baseRevision")

    if not qid or not isinstance(qid, str) or not re.fullmatch(r"Q\d{1,19}", qid):
        return jsonify({"error": "Invalid Wikidata item ID"}), 400
    if not task_type or not isinstance(task_type, str):
        return jsonify({"error": "Invalid task type"}), 400
    if not value or not isinstance(value, str) or not value.strip():
        return jsonify({"error": "Value is required"}), 400

    # If base revision provided, check for conflicts
    if base_revision:
        try:
            entities = get_entities([qid], props="info")
            entity = entities.get(qid)
            if entity:
                current_revision = entity.get("lastrevid")
                if current_revision and str(current_revision) != str(base_revision):
                    return jsonify({
                        "error": "Conflict: entity was modified since editor opened",
                        "conflict": True,
                        "currentRevision": current_revision,
                    }), 409
        except Exception:
            logger.exception("Failed to check revision for %s", qid)
            # Fail open: proceed with edit if revision check fails

    # For now, we just return success. Actual Wikidata edit would require
    # OAuth with edit permissions which Scout doesn't have.
    # The frontend opens the Wikidata page for manual editing.
    return jsonify({
        "success": True,
        "message": "Edit prepared. Opening Wikidata for manual completion.",
        "wikidataUrl": f"https://www.wikidata.org/wiki/{qid}",
    })


# ================= LIST CAMPAIGNS =================
@task_routes.route('/campaigns', methods=['GET'])
def list_campaigns() -> ResponseReturnValue:
    available_campaigns = get_campaigns()
    campaigns = get_campaigns(
        status=request.args.get("status"),
        search=request.args.get("search"),
    )
    try:
        campaigns = filter_campaigns(
            campaigns,
            request.args.get("topic"),
            request.args.get("scope"),
            available_campaigns=available_campaigns,
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    for campaign in campaigns:
        campaign["country_label"] = get_campaign_country_label(campaign["country"])
        campaign["schedule_status"] = campaign_schedule_status(
            campaign.get("start_date"),
            campaign.get("end_date"),
        )
        campaign["task_counts"] = get_campaign_task_counts(campaign)

    user = session.get("user") or {}
    username = user.get("username")
    if not username:
        return jsonify(campaigns)

    window = get_campaign_activity_window()
    try:
        activity = get_editor_campaign_activity(username, campaigns)
        activity_by_campaign = activity["campaigns"]
        window = activity
    except Exception:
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

        raw_cursor = request.args.get("cursor")
        if raw_cursor is not None:
            try:
                cursor = int(raw_cursor)
            except ValueError:
                raise ValueError("Invalid campaign cursor")
            if cursor < 0:
                raise ValueError("Invalid campaign cursor")
        else:
            cursor = None
        try:
            limit = int(request.args.get("limit", QUERY_LIMIT))
        except ValueError:
            raise ValueError("Invalid campaign limit")
        if not 1 <= limit <= MAX_QUERY_LIMIT:
            raise ValueError(
                f"Campaign limit must be between 1 and {MAX_QUERY_LIMIT}"
            )

        all_tasks = []
        seen = set()
        has_more = False

        for task_type in campaign["task_types"]:

            combo_key = make_search_key(
                resolved["name"], campaign["topic"], task_type
            )
            tasks = get_pool_page(combo_key, cursor, limit)

            if not tasks and cursor is None:
                queue_refresh(combo_key)
            if len(tasks) == limit:
                has_more = True

            for task in tasks:
                key = (task["qid"], task_type)
                if key not in seen:
                    seen.add(key)
                    all_tasks.append(task)

        page_tasks = all_tasks[:limit]
        next_cursor = page_tasks[-1]["id"] if has_more and page_tasks else None
        localized_tasks, fallback_metadata = _localize_labels_with_metadata(
            page_tasks,
            _label_language(),
        )
        return jsonify({
            "tasks": localized_tasks,
            "fallback": {
                "labelHydrationFallback": bool(
                    fallback_metadata.get("labelHydrationFallback")
                ),
                "gapValidationFallback": False,
            },
            "nextCursor": next_cursor,
            "hasMore": next_cursor is not None,
            "discovering": not page_tasks and cursor is None,
        })

    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    except Exception as e:
        logger.exception("Campaign failed")
        return jsonify({"error": "Campaign failed"}), 500


# ================= REFRESH CAMPAIGN TASKS =================
@task_routes.route("/campaign/<campaign_id>/refresh", methods=["POST"])
def refresh_campaign(campaign_id: str) -> ResponseReturnValue:
    try:
        campaign = next(
            (item for item in get_campaigns() if item["id"] == campaign_id),
            None,
        )
        if campaign is None:
            return jsonify({"error": "Campaign not found"}), 404

        resolved = resolve_country(campaign["country"])
        if not resolved:
            return jsonify({"error": "Campaign country could not be resolved"}), 500

        refreshes = []
        for task_type in campaign["task_types"]:
            combo_key = make_search_key(
                resolved["name"], campaign["topic"], task_type
            )
            cached_count = count_pool_tasks(combo_key)
            state = get_combo_state(combo_key)
            queue_refresh(combo_key)
            refreshes.append({
                "task_type": task_type,
                "status": "queued",
                "cached_count": cached_count,
                "last_refresh": state.get("last_refresh") if state else None,
            })

        return jsonify({
            "campaign_id": campaign_id,
            "status": "queued",
            "refreshes": refreshes,
        })
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        logger.exception("Campaign refresh failed")
        return jsonify({"error": "Failed to refresh campaign tasks"}), 500
