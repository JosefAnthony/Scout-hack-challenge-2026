import logging
import os
import secrets

from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix

from database.db import ensure_schema
from routes.auth import auth_routes, fetch_wikidata_editcount
from routes.contributions import contributions_routes
from routes.language import language_routes
from routes.tasks import task_routes
from services.campaigns import (
    get_campaign_publication_history,
    get_campaigns,
    get_campaign_task_estimate,
    is_campaign_maintainer,
    set_campaign_publication,
    update_campaign,
    validate_campaign_update,
)
from services.property_catalog import (
    property_applicability_map,
    property_options,
    task_labels,
    topic_options,
    PROPERTIES,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)

app = Flask(__name__)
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


@app.context_processor
def inject_property_catalog():
    return {
        "topic_options": topic_options(),
        "property_options": property_options(),
        "property_topics_json": property_applicability_map(),
        "task_labels_json": task_labels(),
        "property_catalog": {k: {"description": v.description} for k, v in PROPERTIES.items()},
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
    return {
        "current_user": user,
        "is_campaign_maintainer": bool(
            user and is_campaign_maintainer(user.get("username"))
        ),
    }


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/campaigns")
def campaigns():
    return render_template("campaigns.html")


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


def _validate_campaign_csrf():
    submitted_token = request.form.get("csrf_token", "")
    expected_token = session.get("campaign_manage_csrf", "")
    if not submitted_token or not secrets.compare_digest(
        submitted_token, expected_token
    ):
        abort(400, description="Invalid campaign-management token")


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


@app.route("/campaigns/manage/<campaign_id>/edit", methods=["GET", "POST"])
def edit_campaign(campaign_id):
    username, response = _require_campaign_maintainer()
    if response is not None:
        return response

    campaigns = get_campaigns(include_unpublished=True)
    campaign = next((item for item in campaigns if item["id"] == campaign_id), None)
    if campaign is None:
        abort(404)

    csrf_token = _campaign_csrf_token()
    if request.method == "GET":
        return render_template(
            "campaign_edit.html", campaign=campaign, values=campaign,
            csrf_token=csrf_token, error=None,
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
        "topic": request.form.get("topic", ""),
        "task_types": request.form.getlist("task_types"),
    }
    try:
        changes = validate_campaign_update(values)
    except ValueError as exc:
        return render_template(
            "campaign_edit.html", campaign=campaign, values=values,
            csrf_token=csrf_token, error=str(exc),
        ), 400

    result = update_campaign(campaign_id, expected_revision, changes, username)
    if result is None:
        abort(404)
    if result["status"] == "stale":
        current = next(
            item for item in get_campaigns(include_unpublished=True)
            if item["id"] == campaign_id
        )
        return render_template(
            "campaign_edit.html",
            campaign=current,
            values=current,
            csrf_token=csrf_token,
            error=(
                "This campaign changed since you opened the editor. "
                "Your changes were not saved. Review the current version and try again."
            ),
        ), 409

    flash("Campaign changes saved.", "success")
    return redirect(url_for("manage_campaigns"))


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

    result = set_campaign_publication(
        campaign_id,
        published=published_value == "1",
        actor_username=username,
    )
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
    return render_template("campaign_detail.html", campaign=campaign)


if __name__ == "__main__":
    app.run(debug=True, port=5000)
