import logging

from flask import Blueprint, jsonify, request, session

from services.campaigns import get_campaigns, get_campaign, publish_campaign, create_campaign, update_campaign
from services.country_service import get_countries, resolve_country
from services.property_catalog import validate_selection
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


def _query_wikidata(resolved, topic, task_type, limit):
    """Fetch the requested batch directly from WDQS for interactive searches."""
    query = build_query(
        resolved["qid"],
        topic,
        task_type,
        limit=limit,
    )
    raw_tasks = run_query(query)
    tasks = build_tasks(raw_tasks, resolved, topic, task_type)
    tasks, _ = filter_open_tasks(tasks, memoized=True)
    return tasks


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

        # Finder requests query Wikidata immediately. The local pool remains a
        # fallback for pagination and for temporary WDQS/API failures.
        page = None
        direct_error = None
        if cursor is None:
            try:
                page = _query_wikidata(resolved, topic, task_type, limit)
                logger.info(
                    "Queried Wikidata directly: %s | %s | %s",
                    country_name, topic, task_type,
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
            "total": len(tasks) if direct_error is None and cursor is None
            else count_pool_tasks(combo_key),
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
    status = request.args.get('status')
    return jsonify(get_campaigns(status=status))


# ================= RUN CAMPAIGN =================
@task_routes.route('/campaign/<campaign_id>', methods=['GET'])
def run_campaign(campaign_id):

    try:

        campaign = get_campaign(campaign_id)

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


# ================= CAMPAIGN MANAGEMENT =================

@task_routes.route('/campaigns', methods=['POST'])
def create_campaign_endpoint():
    user = session.get('user')
    if not user:
        return jsonify({"error": "Authentication required"}), 401

    data = request.get_json(silent=True) or {}
    try:
        campaign = create_campaign(data, user["username"])
        return jsonify(campaign), 201
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.exception("Campaign creation failed")
        return jsonify({"error": "Failed to create campaign"}), 500


@task_routes.route('/campaigns/<campaign_id>', methods=['GET'])
def get_campaign_endpoint(campaign_id):
    campaign = get_campaign(campaign_id)
    if not campaign:
        return jsonify({"error": "Campaign not found"}), 404
    return jsonify(campaign)


@task_routes.route('/campaigns/<campaign_id>', methods=['PATCH'])
def update_campaign_endpoint(campaign_id):
    user = session.get('user')
    if not user:
        return jsonify({"error": "Authentication required"}), 401

    data = request.get_json(silent=True) or {}
    try:
        campaign = update_campaign(campaign_id, data, user["username"])
        return jsonify(campaign)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.exception("Campaign update failed")
        return jsonify({"error": "Failed to update campaign"}), 500


@task_routes.route('/campaigns/<campaign_id>/publish', methods=['POST'])
def publish_campaign_endpoint(campaign_id):
    user = session.get('user')
    if not user:
        return jsonify({"error": "Authentication required"}), 401

    try:
        campaign = publish_campaign(campaign_id, user["username"])
        return jsonify(campaign)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.exception("Campaign publish failed")
        return jsonify({"error": "Failed to publish campaign"}), 500
