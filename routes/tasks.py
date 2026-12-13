import logging

from flask import Blueprint, jsonify, request, session

from services.campaigns import get_campaigns
from services.country_service import get_countries, resolve_country
from services.property_catalog import resolve_label_language, validate_selection, validate_selection_multi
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


def _query_wikidata(resolved, topic, task_type, limit, language):
    """Fetch the requested batch directly from WDQS for interactive searches."""
    query = build_query(
        resolved["qid"],
        topic,
        task_type,
        limit=limit,
    )
    raw_tasks = run_query(query)
    tasks = build_tasks(raw_tasks, resolved, topic, task_type)
    tasks, _ = filter_open_tasks(tasks, memoized=True, language=language)
    return tasks


def _query_wikidata_multi(resolved, topic, task_types, limit, language):
    """Fetch tasks for multiple task types by querying each and combining results."""
    all_tasks = []
    seen = set()

    for task_type in task_types:
        try:
            query = build_query(
                resolved["qid"],
                topic,
                task_type,
                limit=limit,
            )
            raw_tasks = run_query(query)
            tasks = build_tasks(raw_tasks, resolved, topic, task_type)
            tasks, _ = filter_open_tasks(tasks, memoized=True, language=language)

            for task in tasks:
                key = (task["qid"], task["taskType"])
                if key not in seen:
                    seen.add(key)
                    all_tasks.append(task)
        except (FetchError, ValueError) as exc:
            logger.warning("Direct Wikidata query failed for %s: %s", task_type, exc)
            continue

    # Sort by label for consistent ordering
    all_tasks.sort(key=lambda t: t["label"].lower())
    return all_tasks[:limit]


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
    type_param = request.args.get('type', 'any')
    difficulty = request.args.get('difficulty')
    live = request.args.get('live', '0').lower() in ('1', 'true')
    want_meta = request.args.get('meta', '0').lower() in ('1', 'true')
    label_language = _label_language()

    # Parse task types (comma-separated)
    task_types = [t.strip() for t in type_param.split(',') if t.strip()]

    try:

        limit, cursor = _parse_paging()

        if difficulty and difficulty not in VALID_DIFFICULTIES:
            raise ValueError(
                f"Unknown difficulty: '{difficulty}'. "
                f"Supported: {', '.join(sorted(VALID_DIFFICULTIES))}"
            )

        validate_selection_multi(topic, task_types)

        resolved = resolve_country(country)

        if not resolved:
            raise ValueError(
                f"Unknown country: '{country}'. Use 'all', a country name or QID "
                f"(e.g. 'nigeria', 'Q1033'), or 'africa' for the whole continent"
            )

        country_name = resolved["name"]
        broad_filter = resolved["qid"] == "ALL" or topic == "all" or "any" in task_types
        combo_key = make_search_key(country_name, topic, ",".join(task_types))

        # Finder requests query Wikidata immediately. The local pool remains a
        # fallback for pagination and for temporary WDQS/API failures.
        page = None
        direct_error = None
        if cursor is None:
            try:
                page = _query_wikidata_multi(
                    resolved, topic, task_types, limit, label_language
                )
                logger.info(
                    "Queried Wikidata directly: %s | %s | %s",
                    country_name, topic, ",".join(task_types),
                )
            except (FetchError, ValueError) as exc:
                direct_error = exc
                logger.warning("Direct Wikidata query failed: %s", exc)

        if page is None:
            page = get_pool_page(combo_key, cursor, limit)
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
            following = get_pool_page(combo_key, raw_page[-1]["id"], 1)
            return raw_page[-1]["id"] if following else None

        # Recheck the page against Wikidata before showing it (memoized).
        tasks = apply_difficulty(page)
        if tasks:
            open_tasks, resolved_keys = filter_open_tasks(
                tasks, memoized=True, language=label_language
            )
            if resolved_keys:
                mark_resolved(list(resolved_keys))
                page = get_pool_page(combo_key, cursor, limit)
                tasks = apply_difficulty(page)
                tasks, more_resolved = filter_open_tasks(
                    tasks, memoized=True, language=label_language
                )
                if more_resolved:
                    mark_resolved(list(more_resolved))
            else:
                tasks = open_tasks

        next_cursor = page_cursor(page)
        payload = {
            "tasks": tasks,
            "total": len(tasks) if direct_error is None and cursor is None
            else count_pool_tasks(combo_key),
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
        return jsonify({
            "tasks": localize_labels(page_tasks, _label_language()),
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
