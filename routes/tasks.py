import logging
import re
import secrets

from flask import Blueprint, jsonify, request, session

from services.campaigns import get_campaigns
from services.country_service import get_countries, resolve_country
from services.property_catalog import (
    CATEGORY_CLAIM, get_property, is_gap_open,
    resolve_label_language, validate_selection,
)
from services.claim_payload_service import ClaimPayloadError, build_task_claim
from utils.wikidata_api import WikidataApiError, get_entities
from services.sparql_builder import QUERY_LIMIT, build_query
from services.task_types import build_tasks
from services.cache_service import (
    VALID_DIFFICULTIES,
    count_pool_tasks,
    get_combo_state,
    get_pool_page,
    make_search_key,
    mark_resolved,
    queue_refresh,
)
from services.validation_service import filter_open_tasks, localize_labels
from services.visit_service import record_visit
from utils.fetcher import FetchError, run_query

logger = logging.getLogger(__name__)

task_routes = Blueprint('tasks', __name__)

DEFAULT_LIMIT = 20
MAX_LIMIT = 20


# ================= HELPERS =================
def _parse_paging():

    try:
        limit = int(request.args.get('limit', DEFAULT_LIMIT))
        raw_cursor = request.args.get('cursor')
    except ValueError:
        raise ValueError("limit and cursor must be integers")

    if limit < 1 or limit > MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_LIMIT}")

    try:
        cursor = int(raw_cursor) if raw_cursor not in (None, "", "null") else None
    except ValueError:
        raise ValueError("cursor must be an integer")

    if cursor is not None and cursor < 0:
        raise ValueError("cursor must be 0 or greater")

    return limit, cursor


def _json_response(payload, cache_status=None):
    response = jsonify(payload)
    if cache_status:
        response.headers["X-Scout-Cache"] = cache_status
    return response


def _label_language():
    """Validated label language from ``?lang=``; unsupported -> default."""
    return resolve_label_language(request.args.get('lang'))
def _filter_open_tasks_with_metadata(tasks, **kwargs):
    try:
        return filter_open_tasks(
            tasks,
            **kwargs,
            return_metadata=True,
        )
    except TypeError as exc:
        if "unexpected keyword argument 'return_metadata'" not in str(exc):
            raise

        open_tasks, resolved = filter_open_tasks(tasks, **kwargs)
        metadata = {
            "labelHydrationFallback": False,
            "gapValidationFallback": False,
        }
        return open_tasks, resolved, metadata


def _localize_labels_with_metadata(tasks, language):
    try:
        return localize_labels(
            tasks,
            language,
            return_metadata=True,
        )
    except TypeError as exc:
        if "unexpected keyword argument 'return_metadata'" not in str(exc):
            raise

        localized_tasks = localize_labels(tasks, language)
        return localized_tasks, {
            "labelHydrationFallback": False,
        }
def _query_wikidata(resolved, topic, task_type, limit, language):
    """Fetch the requested batch directly from WDQS for interactive searches."""
    query = build_query(
        resolved["qid"],
        topic,
        task_type,
        limit=limit,
        language=language,
    )
    raw_tasks = run_query(query)
    tasks = build_tasks(
        raw_tasks, resolved, topic, task_type, language=language
    )
    tasks, _, metadata = _filter_open_tasks_with_metadata(
        tasks,
        memoized=True,
        language=language,
    )
    return tasks, metadata


# ================= LIST COUNTRIES =================
@task_routes.route('/countries', methods=['GET'])
def list_countries():
    """Serve the cached country list; the scheduled job refreshes it."""
    try:
        return jsonify(get_countries())
    except Exception as e:
        logger.exception("Failed to list countries")
        return jsonify({"error": "Failed to list countries"}), 500


# ================= NORMAL TASK GENERATOR =================
@task_routes.route('/', methods=['GET'])
@task_routes.route('', methods=['GET'])
def get_tasks():

    country = request.args.get('country', 'all')
    topic = request.args.get('topic', 'all')
    task_type = request.args.get('type', 'any')
    difficulty = request.args.get('difficulty')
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

        validate_selection(topic, task_type)

        resolved = resolve_country(country)

        if not resolved:
            raise ValueError(
                f"Unknown country: '{country}'. Use 'all', a country name or QID "
                f"(e.g. 'nigeria', 'Q1033'), or 'africa' for the whole continent"
            )

        country_name = resolved["name"]
        broad_filter = resolved["qid"] == "ALL" or topic == "all" or task_type == "any"
        combo_key = make_search_key(country_name, topic, task_type)

        # Page loads use the local pool unless an explicit language is selected.
        direct_query = False
        direct_metadata = {}

        if cursor is None and request.args.get("lang") and not live:
            try:
                direct_page, direct_metadata = _query_wikidata(
                    resolved, topic, task_type, limit, label_language
                )
            except (FetchError, ValueError) as exc:
                direct_page = []
                logger.warning("Direct Wikidata query failed: %s", exc)

            if direct_page:
                page = direct_page
                direct_query = True
            else:
                page = get_pool_page(combo_key, cursor, limit)
        else:
            page = get_pool_page(combo_key, cursor, limit)

        if cursor is None and (live or not page):
            queue_refresh(combo_key)

        def apply_difficulty(raw_page):
            if not difficulty:
                return raw_page
            return [t for t in raw_page if t["difficulty"] == difficulty]

        def page_cursor(raw_page):
            if direct_query:
                return None
            if len(raw_page) < limit:
                return None
            following = get_pool_page(combo_key, raw_page[-1]["id"], 1)
            return raw_page[-1]["id"] if following else None

        # Recheck the page against Wikidata using memoized validation.
        tasks = apply_difficulty(page)
        validation_metadata = direct_metadata or {
            "labelHydrationFallback": False,
            "gapValidationFallback": False,
        }
        second_metadata = {
            "labelHydrationFallback": False,
            "gapValidationFallback": False,
        }

        if tasks and not direct_query:
            open_tasks, resolved_keys, validation_metadata = (
                _filter_open_tasks_with_metadata(
                    tasks,
                    memoized=True,
                    language=label_language,
                )
            )
            if resolved_keys:
                mark_resolved(list(resolved_keys))
                page = get_pool_page(combo_key, cursor, limit)
                tasks = apply_difficulty(page)
                tasks, more_resolved, second_metadata = (
                    _filter_open_tasks_with_metadata(
                        tasks,
                        memoized=True,
                        language=label_language,
                    )
                )
                if more_resolved:
                    mark_resolved(list(more_resolved))
            else:
                tasks = open_tasks

        next_cursor = page_cursor(page)
        fallback = {
            key: bool(
                validation_metadata.get(key)
                or second_metadata.get(key)
            )
            for key in ("labelHydrationFallback", "gapValidationFallback")
        }

        payload = {
            "tasks": tasks,
            "fallback": fallback,
           "total": len(page) if direct_query else count_pool_tasks(combo_key),
            "limit": limit,
            "labelLanguage": label_language,
            "cursor": cursor,
            "nextCursor": next_cursor,
            "capped": False,
            "sampled": bool(broad_filter and resolved["qid"] == "ALL"),
            "discovering": bool(live or (not page and cursor is None)),
        }

        status = "queued" if live or not page else "hit"
        return _json_response(payload, status)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    except Exception as e:
        logger.exception("Task generation failed")
        return jsonify({"error": "Failed to fetch tasks"}), 500


# ================= TRACK SCOUT TASK VISITS =================
@task_routes.route('/visits', methods=['POST'])
def track_visit():
    user = session.get('user')
    if not user:
        return '', 204

    payload = request.get_json(silent=True) or {}
    qid = payload.get('qid')
    if (
        not isinstance(qid, str)
        or not qid.startswith('Q')
        or not qid[1:].isdigit()
        or len(qid) > 20
    ):
        return jsonify({"error": "Invalid qid"}), 400

    try:
        record_visit(user["username"], qid)
    except Exception:
        logger.exception("Could not record Scout task visit")
        return jsonify({"error": "Could not record visit"}), 500

    return '', 204


# ================= LIST CAMPAIGNS =================
@task_routes.route('/campaigns', methods=['GET'])
def list_campaigns():
    return jsonify(get_campaigns(
        status=request.args.get("status"),
        search=request.args.get("search"),
    ))


# ================= RUN CAMPAIGN =================
@task_routes.route('/campaign/<campaign_id>', methods=['GET'])
def run_campaign(campaign_id):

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
        if not 1 <= limit <= QUERY_LIMIT:
            raise ValueError(f"Campaign limit must be between 1 and {QUERY_LIMIT}")

        all_tasks = []
        seen = set()

        for task_type in campaign["task_types"]:
            combo_key = make_search_key(
                resolved["name"], campaign["topic"], task_type
            )
            tasks = get_pool_page(combo_key, cursor, limit + 1)

            if not tasks and cursor is None:
                queue_refresh(combo_key)

            for task in tasks:
                key = (task["qid"], task_type)
                if key not in seen:
                    seen.add(key)
                    all_tasks.append(task)

        all_tasks.sort(key=lambda task: task["id"], reverse=True)

        has_more = len(all_tasks) > limit
        page_tasks = all_tasks[:limit]
        next_cursor = page_tasks[-1]["id"] if has_more and page_tasks else None

        localized_tasks, fallback_metadata = _localize_labels_with_metadata(
            page_tasks,
            _label_language(),
        )

        return jsonify({
            "tasks": localized_tasks,
            "fallback": {
                "labelHydrationFallback": fallback_metadata["labelHydrationFallback"],
                "gapValidationFallback": False,
            },
            "nextCursor": next_cursor,
            "hasMore": has_more,
            "discovering": not page_tasks and cursor is None,
        })

    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    except Exception as e:
        logger.exception("Campaign failed")
        return jsonify({"error": "Campaign failed"}), 500


# ================= REFRESH CAMPAIGN TASKS =================
@task_routes.route("/campaign/<campaign_id>/refresh", methods=["POST"])
def refresh_campaign(campaign_id):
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


# ================= CLAIM PAYLOAD PREPARATION =================
CLAIM_TASK_TYPES = {
    "missing_birthdate",
    "missing_genre",
    "missing_official_website",
}


@task_routes.route("/claims/csrf", methods=["GET"])
def claim_csrf():
    if not session.get("user"):
        return jsonify({"error": "Sign in required"}), 401

    token = session.get("claim_csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["claim_csrf"] = token

    return jsonify({"csrf_token": token})


@task_routes.route("/claims/prepare", methods=["POST"])
def prepare_claim():
    if not session.get("user"):
        return jsonify({"error": "Sign in required"}), 401

    submitted_token = request.headers.get("X-CSRF-Token", "")
    expected_token = session.get("claim_csrf", "")
    if not submitted_token or not secrets.compare_digest(
        submitted_token, expected_token
    ):
        return jsonify({"error": "Invalid CSRF token"}), 400

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "A JSON request body is required"}), 400

    qid = body.get("qid")
    task_type = body.get("task_type")
    value = body.get("value")
    source_url = body.get("source_url")

    if not isinstance(qid, str) or not re.fullmatch(r"Q[1-9][0-9]*", qid):
        return jsonify({"error": "A valid Wikidata item ID is required"}), 400

    if not isinstance(task_type, str) or task_type not in CLAIM_TASK_TYPES:
        return jsonify({"error": "Unsupported claim task type"}), 400

    prop = get_property(task_type)
    if not prop or prop.category != CATEGORY_CLAIM:
        return jsonify({"error": "This task does not support claim editing"}), 400

    try:
        entities = get_entities([qid])
    except WikidataApiError:
        logger.exception("Could not verify claim target on Wikidata")
        return jsonify({"error": "Could not verify the Wikidata item; try again"}), 503

    entity = entities.get(qid)
    if not entity:
        return jsonify({"error": "Wikidata item was not found"}), 404

    if not is_gap_open(task_type, entity):
        return jsonify({"error": "This task is already resolved"}), 409

    try:
        payload = build_task_claim(qid, task_type, value, source_url)
    except ClaimPayloadError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify({
        "status": "prepared",
        "submission_enabled": False,
        "message": "Payload prepared. Live Wikidata editing is not configured.",
        "payload": payload,
    })
