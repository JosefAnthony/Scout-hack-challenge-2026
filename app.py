import logging
import os
import secrets

from flask import (
    Flask,
    abort,
    render_template,
    request,
    session,
)
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix

from database.db import ensure_schema
from database.campaigns import CampaignDataError
from routes.auth import auth_routes, fetch_wikidata_editcount
from routes.campaign_management import campaign_management_routes
from routes.contributions import contributions_routes
from routes.task_detail import task_detail_routes
from routes.tasks import task_routes
from services.campaigns import (
    campaign_filter_options,
    get_campaigns,
    get_campaign,
    is_campaign_maintainer,
    validate_campaign_filters,
)
from services.campaign_analytics import record_campaign_view
from services.feature_flags import (
    inline_editing_available,
    inline_editing_enabled,
    read_only_mode,
)
from services.edit_request_security import inline_edit_csrf_token
from services.translations import (
    DEFAULT_LOCALE as DEFAULT_TRANSLATION_LOCALE,
    translation_bundles,
)
from services.property_catalog import (
    property_applicability_map,
    property_options,
    task_labels,
    topic_metadata,
    topic_options,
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
app.register_blueprint(campaign_management_routes)
app.register_blueprint(task_detail_routes)


@app.context_processor
def inject_property_catalog():
    return {
        "topic_options": topic_options(),
        "topic_metadata_json": topic_metadata(),
        "property_options": property_options(),
        "property_topics_json": property_applicability_map(),
        "task_labels_json": task_labels(),
    }


@app.context_processor
def inject_translations():
    return {
        "i18n_catalogs_json": translation_bundles(),
        "i18n_default_locale": DEFAULT_TRANSLATION_LOCALE,
    }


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
    return {
        "current_user": user,
        "is_campaign_maintainer": bool(
            user and is_campaign_maintainer(user.get("username"))
        ),
    }


@app.route("/")
def home():
    return render_template(
        "index.html",
        inline_edit_csrf_token=inline_edit_csrf_token(),
    )


@app.route("/campaigns", methods=["GET"])
def campaigns():
    campaigns = get_campaigns()
    try:
        topic, scope = validate_campaign_filters(
            request.args.get("topic"),
            request.args.get("scope"),
            campaigns,
        )
    except ValueError as exc:
        abort(400, description=str(exc))

    filter_options = campaign_filter_options(campaigns)
    return render_template(
        "campaigns.html",
        campaign_topic_options=filter_options["topics"],
        campaign_scope_options=filter_options["scopes"],
        campaign_filters={"topic": topic, "scope": scope},
    )


@app.route("/campaigns/<campaign_id>")
def campaign_detail(campaign_id):
    campaign = get_campaign(campaign_id)
    if campaign is None:
        abort(404)
    try:
        record_campaign_view(campaign_id)
    except CampaignDataError:
        app.logger.exception("Could not record campaign-view analytics")
    return render_template("campaign_detail.html", campaign=campaign)


if __name__ == "__main__":
    app.run(debug=True, port=5000)
