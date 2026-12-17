"""Individual task detail page."""

import logging

from flask import Blueprint, abort, render_template, request
from flask.typing import ResponseReturnValue

from services.task_details import build_task_detail
from services.task_edit_service import (
    inline_edit_csrf_token,
    remember_inline_edit_baseline,
)
from utils.wikidata_api import WikidataApiError, get_entities

logger = logging.getLogger(__name__)
task_detail_routes = Blueprint("task_detail", __name__)


@task_detail_routes.route("/tasks/<qid>/<task_type>")
def task_detail(qid: str, task_type: str) -> ResponseReturnValue:
    try:
        task = build_task_detail(
            qid,
            task_type,
            label=request.args.get("label"),
            country=request.args.get("country"),
            topic=request.args.get("topic"),
        )
    except ValueError:
        abort(404)
    try:
        entities = get_entities([qid])
    except WikidataApiError as exc:
        logger.warning(
            "Could not capture base revision for task detail %s/%s: %s",
            qid, task_type, exc,
        )
    else:
        entity = entities.get(qid)
        if entity is not None:
            remember_inline_edit_baseline(
                qid, task_type, entity, request.args.get("lang")
            )
    return render_template(
        "task_detail.html",
        task=task,
        inline_edit_csrf_token=inline_edit_csrf_token(),
    )
