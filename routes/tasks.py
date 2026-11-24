import logging

from flask import Blueprint, jsonify, request, session

from services.campaigns import get_campaigns
from services.country_service import get_countries, refresh_countries, resolve_country
from services.sparql_builder import QUERY_LIMIT, TASK_TYPE_FILTERS, TOPICS, build_query
from services.task_types import build_tasks
from services.cache_service import (
    SEARCH_TTL_SECONDS,
    VALID_DIFFICULTIES,
    count_cached_tasks,
    get_cached_search,
    get_cached_tasks,
    make_search_key,
    save_search,
    save_tasks,
)
from services.visit_service import record_visit
from utils.fetcher import FetchError, run_query

logger = logging.getLogger(__name__)

task_routes = Blueprint('tasks', __name__)

DEFAULT_LIMIT = 20
MAX_LIMIT = 100


# ================= HELPERS =================
def _parse_paging():

    try:
        limit = int(request.args.get('limit', DEFAULT_LIMIT))
        offset = int(request.args.get('offset', 0))
    except ValueError:
        raise ValueError("limit and offset must be integers")

    if limit < 1 or limit > MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_LIMIT}")

    if offset < 0:
        raise ValueError("offset must be 0 or greater")

    return limit, offset


def _search_payload(tasks, broad_filter):
    """Shape a live result so it can be stored and reused by later requests."""
    return {
        "tasks": tasks,
        "total": len(tasks),
        "capped": bool(broad_filter and len(tasks) >= QUERY_LIMIT),
        "sampled": bool(broad_filter),
    }


def _page_payload(payload, limit, offset):
    """Apply API paging to a stored full-batch search result."""
    tasks = payload.get("tasks") or []
    return {
        "tasks": tasks[offset:offset + limit],
        "total": payload.get("total", len(tasks)),
        "limit": limit,
        "offset": offset,
        "capped": bool(payload.get("capped")),
        "sampled": bool(payload.get("sampled")),
    }


def _json_response(payload, cache_status=None):
    response = jsonify(payload)
    if cache_status:
        response.headers["X-Scout-Cache"] = cache_status
    return response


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

        limit, offset = _parse_paging()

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
        search_key = make_search_key(country_name, topic, task_type, difficulty)

        # ================= STORED SEARCH CACHE (FAST PATH) =================
        if not live:
            cached_search = get_cached_search(
                search_key, max_age_seconds=SEARCH_TTL_SECONDS
            )
            if cached_search is not None:
                if want_meta:
                    return _json_response(
                        _page_payload(cached_search, limit, offset), "hit"
                    )
                return _json_response(
                    (cached_search.get("tasks") or [])[offset:offset + limit], "hit"
                )

        # ================= LIVE WIKIDATA QUERY (refresh or cache miss) =================
        if live or broad_filter:
            logger.info("Live task query: %s | %s | %s", country_name, topic, task_type)

            # Fetch the full batch once so later pages and API clients can reuse it.
            query = build_query(resolved["qid"], topic, task_type, limit=QUERY_LIMIT)
            data = run_query(query)

            tasks = build_tasks(data, resolved, topic, task_type)
            payload = _search_payload(tasks, broad_filter)
            save_search(search_key, payload)

            if tasks and not broad_filter:
                # Cache writes are best-effort: never fail a query because of them.
                try:
                    save_tasks(tasks)
                except Exception:
                    logger.warning("Could not refresh combo cache", exc_info=True)

            if want_meta:
                return _json_response(_page_payload(payload, limit, offset), "miss")
            return _json_response(payload["tasks"][offset:offset + limit], "miss")

        # ================= COMBO CACHE FOR SPECIFIC FILTERS =================
        cached = get_cached_tasks(
            country_name, topic, task_type, difficulty, limit, offset
        )

        if want_meta:
            total = count_cached_tasks(country_name, topic, task_type, difficulty)
            return _json_response({"tasks": cached, "total": total, "limit": limit,
                                   "offset": offset}, "combo")

        return _json_response(cached, "combo")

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

            query = build_query(resolved["qid"], campaign["topic"], task_type, limit=20)
            data = run_query(query)
            tasks = build_tasks(data, resolved, campaign["topic"], task_type)

            for task in tasks:
                key = (task["qid"], task_type)
                if key not in seen:
                    seen.add(key)
                    all_tasks.append(task)

        return jsonify(all_tasks[:30])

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
