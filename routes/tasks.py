import logging

from flask import Blueprint, jsonify, request, session

from services.campaigns import get_campaigns
from services.country_service import get_countries, refresh_countries, resolve_country
from services.sparql_builder import QUERY_LIMIT, TASK_TYPE_FILTERS, TOPICS, build_query
from services.task_types import build_tasks
from services.cache_service import (
    VALID_DIFFICULTIES,
    count_pool_tasks,
    ensure_combo_state,
    filter_unseen,
    get_combo_state,
    get_pool_page,
    get_task_ids,
    link_combo_tasks,
    make_search_key,
    mark_resolved,
    queue_refresh,
    record_seen,
    save_tasks,
    set_combo_cursor,
)
from services.validation_service import filter_open_tasks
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


def _discover_once(resolved, country_name, topic, task_type):
    """Discover a single batch for a narrow combo with an empty pool."""
    from discover_tasks import combo_aliases, concrete_pairs, next_cursor

    for concrete_topic, concrete_type in concrete_pairs(topic, task_type):
        key = make_search_key(country_name, concrete_topic, concrete_type)
        ensure_combo_state(key, country_name, concrete_topic, concrete_type)
        state = get_combo_state(key) or {"cursor": 0}

        query = build_query(
            resolved["qid"], concrete_topic, concrete_type,
            limit=QUERY_LIMIT, offset=state.get("cursor") or 0,
        )
        data = run_query(query)
        tasks = build_tasks(data, resolved, concrete_topic, concrete_type)

        open_tasks, resolved_keys = filter_open_tasks(tasks)
        if resolved_keys:
            mark_resolved(list(resolved_keys))

        new_tasks = filter_unseen(key, open_tasks)
        if new_tasks:
            save_tasks(new_tasks)
            task_ids = get_task_ids(new_tasks)
            for alias in combo_aliases(country_name, concrete_topic, concrete_type):
                link_combo_tasks(alias, task_ids)

        record_seen(key, [task["qid"] for task in tasks])
        set_combo_cursor(
            key, next_cursor(state.get("cursor") or 0, len(data or [])), success=True
        )


# ================= LIST COUNTRIES =================
@task_routes.route('/countries', methods=['GET'])
def list_countries():
    try:
        countries = get_countries()
        if len(countries) < 100:
            try:
                refresh_countries()
                countries = get_countries()
            except FetchError as e:
                logger.warning("Could not refresh global country list: %s", e)
        return jsonify(countries)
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

    try:

        limit, cursor = _parse_paging()

        if difficulty and difficulty not in VALID_DIFFICULTIES:
            raise ValueError(
                f"Unknown difficulty: '{difficulty}'. "
                f"Supported: {', '.join(sorted(VALID_DIFFICULTIES))}"
            )

        if topic not in TOPICS and topic != "all":
            raise ValueError(
                f"Unknown topic: '{topic}'. Supported: all, {', '.join(sorted(TOPICS))}"
            )

        if task_type not in TASK_TYPE_FILTERS and task_type != "any":
            raise ValueError(
                f"Unknown task type: '{task_type}'. "
                f"Supported: any, {', '.join(sorted(TASK_TYPE_FILTERS))}"
            )

        resolved = resolve_country(country)

        if not resolved:
            raise ValueError(
                f"Unknown country: '{country}'. Use 'all', a country name or QID "
                f"(e.g. 'nigeria', 'Q1033'), or 'africa' for the whole continent"
            )

        country_name = resolved["name"]
        broad_filter = resolved["qid"] == "ALL" or topic == "all" or task_type == "any"
        combo_key = make_search_key(country_name, topic, task_type)

        if live:
            # Refresh is asynchronous: queue it and serve the current pool now.
            queue_refresh(combo_key)
            logger.info("Queued refresh: %s | %s | %s", country_name, topic, task_type)

        page = get_pool_page(combo_key, cursor, limit)

        # A narrow combo with an empty pool gets one discovery batch so the
        # finder is useful before the scheduled job first reaches it.
        if not page and cursor is None and not broad_filter:
            try:
                _discover_once(resolved, country_name, topic, task_type)
            except FetchError:
                logger.warning("One-off discovery failed for %s", combo_key)
            page = get_pool_page(combo_key, cursor, limit)

        if not page and cursor is None and broad_filter:
            queue_refresh(combo_key)

        def apply_difficulty(raw_page):
            if not difficulty:
                return raw_page
            return [t for t in raw_page if t["difficulty"] == difficulty]

        def page_cursor(raw_page):
            return raw_page[-1]["id"] if len(raw_page) == limit else None

        # Recheck the page against Wikidata before showing it (memoized).
        tasks = apply_difficulty(page)
        if tasks:
            open_tasks, resolved_keys = filter_open_tasks(tasks, memoized=True)
            if resolved_keys:
                mark_resolved(list(resolved_keys))
                page = get_pool_page(combo_key, cursor, limit)
                tasks = apply_difficulty(page)
                tasks, more_resolved = filter_open_tasks(tasks, memoized=True)
                if more_resolved:
                    mark_resolved(list(more_resolved))
            else:
                tasks = open_tasks

        next_cursor = page_cursor(page)
        payload = {
            "tasks": tasks,
            "total": count_pool_tasks(combo_key),
            "limit": limit,
            "cursor": cursor,
            "nextCursor": next_cursor,
            "capped": False,
            "sampled": bool(broad_filter and resolved["qid"] == "ALL"),
            "discovering": bool(live or (not tasks and broad_filter)),
        }
        status = "queued" if live else "hit" if get_combo_state(combo_key) else "miss"
        return _json_response(payload, status)

    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    except FetchError as e:
        logger.warning("WDQS failure: %s", e)
        return jsonify({
            "error": "Wikidata Query Service is unavailable right now. "
                     "Please try again shortly."
        }), 502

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
    return jsonify(get_campaigns())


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

        all_tasks = []
        seen = set()

        for task_type in campaign["task_types"]:

            combo_key = make_search_key(
                resolved["name"], campaign["topic"], task_type
            )
            tasks = get_pool_page(combo_key, None, QUERY_LIMIT)

            if not tasks:
                try:
                    _discover_once(
                        resolved, resolved["name"], campaign["topic"], task_type
                    )
                except FetchError:
                    logger.warning("Campaign discovery failed for %s", combo_key)
                tasks = get_pool_page(combo_key, None, QUERY_LIMIT)

            for task in tasks:
                key = (task["qid"], task_type)
                if key not in seen:
                    seen.add(key)
                    all_tasks.append(task)

        return jsonify(all_tasks[:QUERY_LIMIT])

    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    except FetchError as e:
        logger.warning("WDQS failure during campaign: %s", e)
        return jsonify({
            "error": "Wikidata Query Service is unavailable right now. "
                     "Please try again shortly."
        }), 502

    except Exception as e:
        logger.exception("Campaign failed")
        return jsonify({"error": "Campaign failed"}), 500
