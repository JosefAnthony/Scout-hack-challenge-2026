from flask import Blueprint, abort, render_template, request

from services.task_details import build_task_detail
from services.edit_request_security import inline_edit_csrf_token

task_detail_routes = Blueprint("task_detail", __name__)


@task_detail_routes.route("/tasks/<qid>/<task_type>")
def task_detail(qid: str, task_type: str) -> str:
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
    return render_template(
        "task_detail.html",
        task=task,
        inline_edit_csrf_token=inline_edit_csrf_token(),
    )
