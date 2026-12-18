(function () {
    "use strict";

    var PREVIEW_ENDPOINT = "/campaigns/manage/tasks-preview";
    var MAX_TASKS = 5;

    function taskDetailUrl(task) {
        var params = new URLSearchParams();
        if (task.label) params.set("label", task.label);
        if (task.country) params.set("country", task.country);
        if (task.topic) params.set("topic", task.topic);
        var query = params.toString();
        var path = "/tasks/" + encodeURIComponent(task.qid) +
            "/" + encodeURIComponent(task.taskType);
        return query ? path + "?" + query : path;
    }

    function element(tag, className, text) {
        var node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined && text !== null) node.textContent = String(text);
        return node;
    }

    function renderTask(task) {
        var item = element("li");
        var head = element("div", "task-head");
        var title = element(
            "a",
            "task-title",
            task.label || task.qid || "Task"
        );
        title.href = taskDetailUrl(task);
        head.appendChild(title);
        head.appendChild(element(
            "span",
            "badge badge-" + (task.difficulty || "general"),
            task.difficulty || "general"
        ));
        item.appendChild(head);

        var metaParts = [];
        if (task.qid) metaParts.push(task.qid);
        if (task.country) metaParts.push(task.country);
        if (task.topic) metaParts.push(String(task.topic).replace(/_/g, " "));
        if (metaParts.length) {
            item.appendChild(element("p", "task-meta", metaParts.join(" · ")));
        }

        if (task.property) {
            var missing = element("p", "task-missing");
            missing.appendChild(element("span", "label", "Missing: "));
            missing.appendChild(document.createTextNode(task.property));
            item.appendChild(missing);
        }
        if (task.taskType === "missing_reference" && task.message) {
            item.appendChild(element("p", "task-message", task.message));
        }
        if (task.action) {
            var detail = element("p", "task-detail");
            detail.appendChild(element("span", "label", "What to do: "));
            detail.appendChild(element("strong", "", task.action));
            item.appendChild(detail);
        }
        if (task.hint) {
            var hint = element("p", "task-hint");
            hint.appendChild(element("span", "label", "Where to look: "));
            hint.appendChild(document.createTextNode(task.hint));
            item.appendChild(hint);
        }
        if (task.wikidataUrl) {
            var open = element("p", "task-open");
            var link = element("a", "", "Open in Wikidata ↗");
            link.href = task.wikidataUrl;
            link.target = "_blank";
            link.rel = "noopener";
            open.appendChild(link);
            item.appendChild(open);
        }
        return item;
    }

    function renderPreview(container, payload) {
        container.replaceChildren();
        container.hidden = false;

        var tasks = Array.isArray(payload.tasks) ? payload.tasks : [];
        var status = payload.status || (tasks.length ? "ready" : "empty");
        container.dataset.state = status;

        var message = element(
            "p",
            "campaign-task-preview-message",
            payload.message || (
                status === "error"
                    ? "We couldn't preview matching tasks right now. Please try again."
                    : "No matching task examples were returned."
            )
        );
        message.setAttribute("role", status === "error" ? "alert" : "status");
        container.appendChild(message);

        if (status === "ready" && tasks.length) {
            var list = element("ul", "task-list campaign-task-preview-list");
            list.setAttribute("aria-label", "Matching task examples");
            tasks.slice(0, MAX_TASKS).forEach(function (task) {
                if (task && typeof task === "object") {
                    list.appendChild(renderTask(task));
                }
            });
            if (list.children.length) container.appendChild(list);
        }
    }

    function setup() {
        var button = document.querySelector("[data-campaign-task-preview]");
        var results = document.querySelector("[data-campaign-task-preview-results]");
        if (!button || !results) return;

        var form = button.closest("form") || document.querySelector(
            "form.campaign-create-form, form.campaign-edit-form"
        );
        if (!form) return;

        button.addEventListener("click", function () {
            if (button.disabled) return;

            var endpoint = button.dataset.campaignTaskPreviewUrl || PREVIEW_ENDPOINT;
            var formData = new FormData(form);

            button.disabled = true;
            button.setAttribute("aria-busy", "true");
            results.hidden = false;
            results.dataset.state = "loading";
            results.replaceChildren(
                element(
                    "p",
                    "campaign-task-preview-message",
                    "Checking matching tasks…"
                )
            );

            fetch(endpoint, {
                method: "POST",
                body: formData,
                headers: { "Accept": "application/json" },
                credentials: "same-origin"
            })
                .then(function (response) {
                    return response.json()
                        .catch(function () { return null; })
                        .then(function (payload) {
                            if (!payload || typeof payload !== "object") {
                                payload = {};
                            }
                            if (!response.ok) {
                                payload.status = "error";
                                payload.tasks = [];
                                if (!payload.message) {
                                    payload.message = response.status === 400
                                        ? "Check the campaign settings and try the preview again."
                                        : "We couldn't preview matching tasks right now. Please try again.";
                                }
                            }
                            return payload;
                        });
                })
                .then(function (payload) {
                    renderPreview(results, payload);
                })
                .catch(function () {
                    renderPreview(results, {
                        status: "error",
                        message: "We couldn't reach the preview service. Check your connection and try again.",
                        tasks: []
                    });
                })
                .finally(function () {
                    button.disabled = false;
                    button.removeAttribute("aria-busy");
                });
        });
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", setup);
    } else {
        setup();
    }
})();
