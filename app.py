import csv
import logging
import os
import secrets
from io import StringIO

from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_cors import CORS
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.middleware.proxy_fix import ProxyFix

from database.db import ensure_schema
from routes.auth import auth_routes, fetch_wikidata_editcount
from routes.contributions import contributions_routes
from routes.language import language_routes
from routes.task_detail import task_detail_routes
from routes.tasks import task_routes
from services.campaign_analytics import (
    get_campaign_analytics_report,
    record_campaign_view,
)
from services.campaigns import (
    campaign_filter_options,
    create_campaign,
    get_campaign_by_id,
    get_campaign_country_label,
    get_campaign_country_options,
    get_campaign_publication_history,
    get_campaigns,
    get_campaign_task_estimate,
    is_campaign_maintainer,
    preview_campaign_tasks,
    set_campaign_publication,
    update_campaign,
    validate_campaign_filters,
    validate_campaign_update,
)
from services.feature_flags import (
    inline_editing_available,
    inline_editing_enabled,
    read_only_mode,
)
from services.preferences_service import get_preferences, DEFAULT_PREFERENCES
from services.task_edit_service import inline_edit_csrf_token
from services.property_catalog import (
    get_property,
    get_topic,
    property_applicability_map,
    property_descriptions,
    property_options,
    task_labels,
    topic_metadata,
    topic_options,
    PROPERTIES,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
app = Flask(__name__)

MAX_REQUEST_BODY_BYTES = 16 * 1024
MAX_QUERY_VALUE_LENGTH = 256
MAX_QUERY_PARAMETERS = 30

app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BODY_BYTES


@app.before_request
def validate_request_limits():
    if len(request.args) > MAX_QUERY_PARAMETERS:
        return jsonify(error="Too many query parameters."), 400

    for key, value in request.args.items(multi=True):
        if (
            len(key) > MAX_QUERY_VALUE_LENGTH
            or len(value) > MAX_QUERY_VALUE_LENGTH
        ):
            return jsonify(error="Query parameter is too long."), 400

    if (
        request.content_length is not None
        and request.content_length > MAX_REQUEST_BODY_BYTES
    ):
        return jsonify(error="Request body is too large."), 400


@app.errorhandler(RequestEntityTooLarge)
def handle_request_too_large(error):
    return jsonify(error="Request body is too large."), 400

    if request.content_length and request.content_length > app.config["MAX_CONTENT_LENGTH"]:
        return 
        jsonify(error="Request body is too large."), 400
        request.content_length
        and request.content_length > app.config["MAX_CONTENT_LENGTH"]
    ):
        return jsonify(error="Request body is too large."), 400


@app.errorhandler(RequestEntityTooLarge)
def handle_request_too_large(error):
    return jsonify(error="Request body is too large."), 400


CORS(app)

secret_key = os.environ.get("SECRET_KEY")
if not secret_key:
    # Fine for local development, but sign-ins will not survive a restart.
    secret_key = secrets.token_hex(32)
    logging.warning(
        "SECRET_KEY is not set; generated a temporary one. "
        "Set SECRET_KEY in the environment for stable sessions."
    )
app.secret_key = secret_key

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "").lower()
    in {"1", "true", "yes"},
)

# Toolforge terminates TLS in front of gunicorn, so trust its forwarded
# headers when building the OAuth callback URL.
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)

ensure_schema()

app.register_blueprint(task_routes, url_prefix="/api/tasks")
app.register_blueprint(auth_routes)
app.register_blueprint(contributions_routes)
app.register_blueprint(language_routes)
app.register_blueprint(task_detail_routes)


@app.context_processor
def inject_property_catalog():
    return {
        "topic_options": topic_options(),
        "topic_metadata_json": topic_metadata(),
        "property_options": property_options(),
        "property_topics_json": property_applicability_map(),
        "property_descriptions": property_descriptions(),
        "task_labels_json": task_labels(),
        "property_catalog": {k: {"description": v.description} for k, v in PROPERTIES.items()},
    }


def _load_user_preferences(user):
    preferences = dict(DEFAULT_PREFERENCES)
    if not user:
        return preferences
    preferences = session.get("preferences")
    if not preferences:
        try:
            preferences = get_preferences(user.get("username", ""))
        except Exception:
            preferences = dict(DEFAULT_PREFERENCES)
        session["preferences"] = preferences
    return preferences


@app.before_request
def load_preferences_for_signed_in_user():
    user = session.get("user")
    if user and not session.get("preferences"):
        session["preferences"] = _load_user_preferences(user)


@app.context_processor
def inject_inline_edit_flags():
    return {
        "inline_editing_enabled": inline_editing_enabled(),
        "inline_editing_available": inline_editing_available(),
        "read_only_mode": read_only_mode(),
    }


@app.context_processor
def inject_current_user():
    user = session.get("user")
    if user and user.get("editcount_site") != "wikidata":
        # Sessions created before the switch still hold the global SUL count;
        # replace it with the Wikidata count once, on the next page render.
        try:
            editcount = fetch_wikidata_editcount(user.get("username", ""))
        except Exception as exc:
            logging.warning("Could not refresh the Wikidata edit count: %s", exc)
            editcount = None
        user = dict(user)
        user["editcount"] = editcount
        user["editcount_site"] = "wikidata"
        session["user"] = user

    preferences = _load_user_preferences(user)
    return {
        "current_user": user,
        "is_campaign_maintainer": bool(
            user and is_campaign_maintainer(user.get("username"))
        ),
        "user_preferences": preferences,
        "campaign_country_label": get_campaign_country_label,
    }


@app.route("/")
def home():
    return render_template(
        "index.html",
        inline_edit_csrf_token=inline_edit_csrf_token(),
    )


@app.route("/campaigns", methods=["GET"])
def campaigns():
    public_campaigns = get_campaigns()
    try:
        topic, scope = validate_campaign_filters(
            request.args.get("topic"),
            request.args.get("scope"),
            public_campaigns,
        )
    except ValueError as exc:
        abort(400, description=str(exc))

    filter_options = campaign_filter_options(public_campaigns)
    return render_template(
        "campaigns.html",
        campaign_topic_options=filter_options["topics"],
        campaign_scope_options=filter_options["scopes"],
        campaign_filters={"topic": topic, "scope": scope},
    )


@app.route("/events")
def event_landing():
    campaigns = get_campaigns(status="published")
    return render_template("event_landing.html", campaigns=campaigns)


def _require_campaign_maintainer():
    user = session.get("user")
    if not user:
        return None, redirect(url_for("auth.login", next=request.path))

    username = user.get("username")
    if not is_campaign_maintainer(username):
        abort(403)
    return username, None


def _campaign_csrf_token():
    csrf_token = session.get("campaign_manage_csrf")
    if not csrf_token:
        csrf_token = secrets.token_urlsafe(32)
        session["campaign_manage_csrf"] = csrf_token
    return csrf_token


def _campaign_country_options(selected=None):
    """Country/region options for the campaign forms."""
    return get_campaign_country_options(selected=selected, include_all=True)


def _validate_campaign_csrf():
    submitted_token = request.form.get("csrf_token", "")
    expected_token = session.get("campaign_manage_csrf", "")
    if not submitted_token or not secrets.compare_digest(
        submitted_token, expected_token
    ):
        abort(400, description="Invalid campaign-management token")


def _campaign_form_values():
    return {
        "name": request.form.get("name", ""),
        "description": request.form.get("description", ""),
        "country": request.form.get("country", ""),
        "geographic_scope": request.form.get("geographic_scope", ""),
        "start_date": request.form.get("start_date", ""),
        "end_date": request.form.get("end_date", ""),
        "image_url": request.form.get("image_url", ""),
        "topic": request.form.get("topic", ""),
        "task_types": request.form.getlist("task_types"),
    }


def _campaign_preview_json(payload, status_code):
    response = jsonify(payload)
    response.status_code = status_code
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    return response


@app.route("/campaigns/manage/tasks-preview", methods=["POST"])
def campaign_tasks_preview():
    _, response = _require_campaign_maintainer()
    if response is not None:
        return response

    _validate_campaign_csrf()
    try:
        preview = preview_campaign_tasks(_campaign_form_values())
    except ValueError as exc:
        return _campaign_preview_json(
            {
                "status": "error",
                "message": str(exc),
                "tasks": [],
            },
            400,
        )

    status_code = 502 if preview["status"] == "error" else 200
    return _campaign_preview_json(preview, status_code)


@app.route("/campaigns/manage")
def manage_campaigns():
    _, response = _require_campaign_maintainer()
    if response is not None:
        return response

    campaigns = get_campaigns(include_unpublished=True)
    for campaign in campaigns:
        campaign["estimated_task_count"] = get_campaign_task_estimate(campaign)

    return render_template(
        "campaign_manage.html",
        campaigns=campaigns,
        publication_history=get_campaign_publication_history(),
        csrf_token=_campaign_csrf_token(),
    )


@app.route("/campaigns/manage/analytics.csv")
def export_campaign_analytics():
    _, response = _require_campaign_maintainer()
    if response is not None:
        return response

    report = get_campaign_analytics_report()
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        [
            "campaign_id",
            "status",
            "period_start_utc",
            "period_end_utc",
            "campaign_views",
            "task_opens",
            "task_completions",
        ]
    )
    for campaign in report["campaigns"]:
        writer.writerow(
            [
                campaign["campaign_id"],
                campaign["status"],
                report["period_start"],
                report["period_end"],
                campaign["campaign_views"],
                campaign["task_opens"],
                campaign["task_completions"],
            ]
        )

    response = make_response(output.getvalue())
    response.mimetype = "text/csv"
    response.headers["Content-Disposition"] = (
        'attachment; filename="campaign-analytics-90-days.csv"'
    )
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    return response


@app.route("/campaigns/manage/new", methods=["GET", "POST"])
def create_campaign_form():
    username, response = _require_campaign_maintainer()
    if response is not None:
        return response

    # Ensure seeded campaigns exist before selecting a new ID.
    get_campaigns(include_unpublished=True)
    values = {
        "name": "",
        "description": "",
        "country": "",
        "geographic_scope": "",
        "start_date": "",
        "end_date": "",
        "image_url": "",
        "topic": "",
        "task_types": [],
    }
    if request.method == "GET":
        return render_template(
            "campaign_create.html",
            values=values,
            csrf_token=_campaign_csrf_token(),
            error=None,
            country_options=_campaign_country_options(values["country"]),
        )

    _validate_campaign_csrf()
    values = {
        "name": request.form.get("name", ""),
        "description": request.form.get("description", ""),
        "country": request.form.get("country", ""),
        "geographic_scope": request.form.get("geographic_scope", ""),
        "start_date": request.form.get("start_date", ""),
        "end_date": request.form.get("end_date", ""),
        "image_url": request.form.get("image_url", ""),
        "topic": request.form.get("topic", ""),
        "task_types": request.form.getlist("task_types"),
    }
    try:
        changes = validate_campaign_update(values)
    except ValueError as exc:
        return render_template(
            "campaign_create.html",
            values=values,
            csrf_token=_campaign_csrf_token(),
            error=str(exc),
            country_options=_campaign_country_options(values["country"]),
        ), 400

    campaign_id = create_campaign(changes, creator=username)
    if request.form.get("action") == "publish":
        try:
            set_campaign_publication(campaign_id, True, username)
        except ValueError as exc:
            flash(
                f"Draft saved: {changes['name']}, but it could not be published: {exc}",
                "error",
            )
        else:
            flash(
                f"Campaign published: {changes['name']}. "
                "It is now available on the public campaigns page.",
                "success",
            )
    else:
        flash(
            f"Draft saved: {changes['name']}. It remains private until published.",
            "success",
        )
    return redirect(url_for("manage_campaigns", _anchor=f"campaign-{campaign_id}"))


@app.route("/campaigns/manage/<campaign_id>/edit", methods=["GET", "POST"])
def edit_campaign(campaign_id):
    username, response = _require_campaign_maintainer()
    if response is not None:
        return response

    campaign = get_campaign_by_id(campaign_id, include_unpublished=True)
    if campaign is None:
        abort(404)

    csrf_token = _campaign_csrf_token()
    if request.method == "GET":
        return render_template(
            "campaign_edit.html", campaign=campaign, values=campaign,
            csrf_token=csrf_token, error=None,
            country_options=_campaign_country_options(campaign["country"]),
        )

    _validate_campaign_csrf()
    try:
        expected_revision = int(request.form.get("revision", ""))
    except (TypeError, ValueError):
        abort(400, description="Invalid campaign revision")

    values = {
        "name": request.form.get("name", ""),
        "description": request.form.get("description", ""),
        "country": request.form.get("country", ""),
        "geographic_scope": request.form.get("geographic_scope", ""),
        "start_date": request.form.get("start_date", ""),
        "end_date": request.form.get("end_date", ""),
        "image_url": request.form.get("image_url", ""),
        "topic": request.form.get("topic", ""),
        "task_types": request.form.getlist("task_types"),
    }
    try:
        changes = validate_campaign_update(values)
    except ValueError as exc:
        return render_template(
            "campaign_edit.html", campaign=campaign, values=values,
            csrf_token=csrf_token, error=str(exc),
            country_options=_campaign_country_options(values["country"]),
        ), 400

    result = update_campaign(campaign_id, expected_revision, changes, username)
    if result is None:
        abort(404)
    if result["status"] == "stale":
        current = get_campaign_by_id(campaign_id, include_unpublished=True)
        if current is None:
            abort(404)
        return render_template(
            "campaign_edit.html",
            campaign=current,
            values=current,
            csrf_token=csrf_token,
            error=(
                "This campaign changed since you opened the editor. "
                "Your changes were not saved. Review the current version and try again."
            ),
            country_options=_campaign_country_options(current["country"]),
        ), 409

    flash("Campaign changes saved.", "success")
    return redirect(url_for("manage_campaigns"))


def _render_campaign_preview(campaign, status=200, error=None):
    task_type = campaign["task_types"][0]
    task_definition = get_property(task_type)
    topic_definition = get_topic(campaign["topic"])
    sample_task = {
        "label": f"Example {topic_definition.label.lower()} item",
        "country": (
            campaign["geographic_scope"]
            or get_campaign_country_label(campaign["country"])
        ),
        "topic": topic_definition.label,
        "taskType": task_type,
        "message": task_definition.message,
        "property": task_definition.display_label,
        "action": task_definition.action,
        "difficulty": task_definition.difficulty,
        "hint": task_definition.hint,
    }
    response = make_response(render_template(
        "campaign_preview.html",
        campaign=campaign,
        sample_task=sample_task,
        error=error,
    ), status)
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.route("/campaigns/manage/<campaign_id>/preview", methods=["GET", "POST"])
def preview_campaign(campaign_id):
    _, response = _require_campaign_maintainer()
    if response is not None:
        return response
    campaign = next(
        (item for item in get_campaigns(include_unpublished=True)
         if item["id"] == campaign_id),
        None,
    )
    if campaign is None:
        abort(404)
    if request.method == "GET":
        return _render_campaign_preview(campaign)

    _validate_campaign_csrf()
    try:
        expected_revision = int(request.form.get("revision", ""))
    except (TypeError, ValueError):
        abort(400, description="Invalid campaign revision")
    if expected_revision != campaign["revision"]:
        return _render_campaign_preview(
            campaign, status=409,
            error="This campaign changed since you opened the editor. "
                  "This preview shows the latest saved version.",
        )
    values = {
        "name": request.form.get("name", ""),
        "description": request.form.get("description", ""),
        "country": request.form.get("country", ""),
        "geographic_scope": request.form.get("geographic_scope", ""),
        "start_date": request.form.get("start_date", ""),
        "end_date": request.form.get("end_date", ""),
        "image_url": request.form.get("image_url", ""),
        "topic": request.form.get("topic", ""),
        "task_types": request.form.getlist("task_types"),
    }
    try:
        changes = validate_campaign_update(values)
    except ValueError as exc:
        return render_template(
            "campaign_edit.html", campaign=campaign, values=values,
            csrf_token=_campaign_csrf_token(), error=str(exc),
            country_options=_campaign_country_options(values["country"]),
        ), 400
    return _render_campaign_preview({**campaign, **changes})


@app.route(
    "/campaigns/manage/<campaign_id>/publication",
    methods=["POST"],
)
def change_campaign_publication(campaign_id):
    username, response = _require_campaign_maintainer()
    if response is not None:
        return response

    _validate_campaign_csrf()

    published_value = request.form.get("published")
    if published_value not in {"0", "1"}:
        abort(400, description="Invalid publication state")

    try:
        result = set_campaign_publication(
            campaign_id,
            published=published_value == "1",
            actor_username=username,
        )
    except ValueError as exc:
        abort(400, description=str(exc))
    if result is None:
        abort(404)

    if result["changed"]:
        state = "published" if result["is_published"] else "unpublished"
        flash(f"Campaign {state}.", "success")
    else:
        flash("Campaign publication status was already up to date.", "info")
    return redirect(url_for("manage_campaigns"))


@app.route("/campaigns/<campaign_id>")
def campaign_detail(campaign_id):
    campaign = next(
        (item for item in get_campaigns() if item["id"] == campaign_id),
        None,
    )
    if campaign is None:
        abort(404)
    try:
        record_campaign_view(campaign_id)
    except Exception:
        app.logger.exception("Could not record campaign-view analytics")
    return render_template("campaign_detail.html", campaign=campaign)


if __name__ == "__main__":
    app.run(debug=True, port=5000)
