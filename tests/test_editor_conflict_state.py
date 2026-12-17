from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EDITOR_JS = ROOT / "static" / "task-editor.js"
STYLE_CSS = ROOT / "static" / "style.css"
INDEX_TEMPLATE = ROOT / "templates" / "index.html"
DETAIL_TEMPLATE = ROOT / "templates" / "task_detail.html"


def _read(path):
    return path.read_text(encoding="utf-8")


def test_conflict_state_markup_and_styles_are_available():
    editor = _read(EDITOR_JS)
    css = _read(STYLE_CSS)

    assert 'data-task-editor-conflict role="alert" hidden' in editor
    assert 'data-task-editor-conflict-title' in editor
    assert 'data-task-editor-conflict-message' in editor
    assert 'data-task-editor-conflict-reload' in editor
    assert '>Reload latest information</button>' in editor
    assert 'data-task-editor-conflict-dismiss' in editor
    assert ">Dismiss</button>" in editor
    assert ".task-editor-conflict {" in css
    assert ".task-editor-conflict[hidden] { display: none; }" in css
    assert ".task-editor-conflict-actions {" in css


def test_conflict_responses_are_recognized():
    editor = _read(EDITOR_JS)

    assert "function isConflictResponse(response, payload)" in editor
    assert "response.status === 409" in editor
    assert 'payload.status === "conflict"' in editor
    assert 'payload.status === "conflicted"' in editor
    assert 'payload.code === "edit_conflict"' in editor
    assert "payload.conflict === true" in editor
    assert "payload.conflicted === true" in editor


def test_success_is_recorded_after_backend_response():
    editor = _read(EDITOR_JS)

    assert "function sendEditRequest(task, values, callbacks)" in editor
    assert 'recordEditorOutcome(task, "succeeded")' in editor
    assert 'const outcome = (' in editor
    assert '"already_resolved"' in editor
    assert ': "conflict"' in editor
    assert "recordEditorOutcome(task, outcome)" in editor
    assert 'recordEditorOutcome(task, "failed")' in editor
    assert 'recordEditorEvent("editor_succeeded", task)' not in editor
    assert "handlers.onSuccess(payload || {})" in editor
    assert "handlers.onConflict(payload || {})" in editor
    assert "handlers.onError(payload || {}, response.status)" in editor


def test_conflict_keeps_entered_values_and_reloads_latest_information():
    editor = _read(EDITOR_JS)

    assert "function showConflictState(editor, task, payload, handlers)" in editor
    assert "Your entered values are still here" in editor
    assert "function dismissConflictState(editor)" in editor
    assert "handlers.onDismiss(editor)" in editor
    assert "function reloadEditorFromConflict(editor, task)" in editor
    assert "applyTaskUpdate(task, payload)" in editor
    assert "loadEditorPrerequisite(editor, task, {" in editor
    assert "entity: (" in editor
    assert "showConflictState," in editor
    assert "dismissConflictState," in editor
    assert "reloadEditorFromConflict," in editor


def test_finder_wires_conflict_callbacks_without_closing_or_reloading_page():
    index = _read(INDEX_TEMPLATE)

    assert "function updateTaskCard(editor, task)" in index
    assert "ScoutTaskEditor.commitEditorForm(editor, task, {" in index
    assert "onConflict: function (payload)" in index
    assert "ScoutTaskEditor.showConflictState(editor, task, payload, {" in index
    assert "onReload: function (updatedTask, currentEditor)" in index
    assert "saveFinderSnapshot();" in index
    assert "performCloseEditor(trigger, editor, { source: \"saved\" });" in index
    assert "data-task-editor-conflict-reload" in index
    assert "ScoutTaskEditor.reloadEditorFromConflict(editor, task);" in index
    assert "data-task-editor-conflict-dismiss" in index
    assert "ScoutTaskEditor.dismissConflictState(editor);" in index
    assert "window.location.reload" not in index
    assert "style.css?v=23" in index


def test_task_detail_wires_conflict_reload_context():
    detail = _read(DETAIL_TEMPLATE)

    assert "function updateTaskDetailContext(task)" in detail
    assert "onSave: updateTaskDetailContext," in detail
    assert "onReload: updateTaskDetailContext" in detail
    assert "style.css?v=23" in detail
