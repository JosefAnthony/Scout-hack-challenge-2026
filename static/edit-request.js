/*
 * Shared client-side wrapper for Scout inline edit requests.
 *
 * Every task-type form submits through ScoutEditRequest.submitEdit so that
 * CSRF headers, JSON serialization, response parsing, error handling,
 * submitting state and duplicate-request protection live in one place.
 */
(function (global) {
    "use strict";

    const EDIT_ENDPOINT = "/api/tasks/edits";
    const CSRF_HEADER = "X-CSRF-Token";

    const DEFAULT_MESSAGES = {
        validation: "Please check the form and try again.",
        forbidden: "You cannot save this edit right now.",
        conflict: "This task changed while you were editing it.",
        server: "Scout could not save this edit. Please try again.",
        network: "Could not reach Scout. Check your connection and try again.",
        invalid_response: "Scout sent an unexpected response. Please try again."
    };

    const inFlight = new Map();

    function csrfToken() {
        const doc = global.document;
        if (!doc) return "";
        const meta = doc.querySelector('meta[name="csrf-token"]');
        if (meta && typeof meta.content === "string" && meta.content) {
            return meta.content;
        }
        const body = doc.body;
        if (body && body.dataset && body.dataset.inlineEditCsrf) {
            return body.dataset.inlineEditCsrf;
        }
        return "";
    }

    function buildHeaders() {
        const headers = {
            "Content-Type": "application/json",
            Accept: "application/json"
        };
        const token = csrfToken();
        if (token) headers[CSRF_HEADER] = token;
        return headers;
    }

    function serializeEditRequest(edit) {
        const source = edit && typeof edit === "object" ? edit : {};
        const changes = (
            source.changes && typeof source.changes === "object"
                ? source.changes
                : {}
        );
        return JSON.stringify({
            qid: source.qid,
            taskType: source.taskType,
            changes
        });
    }

    function requestKey(edit) {
        const source = edit && typeof edit === "object" ? edit : {};
        return `${source.qid || ""}:${source.taskType || ""}`;
    }

    function kindForStatus(status) {
        if (status === 400 || status === 422) return "validation";
        if (status === 401 || status === 403) return "forbidden";
        if (status === 409) return "conflict";
        return "server";
    }

    function normalizeFieldErrors(data) {
        if (!data || typeof data !== "object") return {};
        const source = data.fieldErrors || data.field_errors || data.errors;
        if (!source || typeof source !== "object" || Array.isArray(source)) {
            return {};
        }
        const result = {};
        Object.keys(source).forEach(name => {
            const value = source[name];
            const message = Array.isArray(value) ? value.join(" ") : value;
            if (typeof message === "string" && message.trim()) {
                result[name] = message.trim();
            }
        });
        return result;
    }

    function failure(kind, status, data, message) {
        return {
            ok: false,
            kind,
            status,
            data: data || null,
            message: message || DEFAULT_MESSAGES[kind] || DEFAULT_MESSAGES.server,
            fieldErrors: normalizeFieldErrors(data)
        };
    }

    async function parseEditResponse(response) {
        if (!response || typeof response.status !== "number") {
            return failure("invalid_response", 0, null);
        }
        let data = null;
        try {
            const text = await response.text();
            data = text ? JSON.parse(text) : null;
        } catch (error) {
            data = null;
        }
        if (response.ok) {
            if (data !== null && typeof data !== "object") {
                return failure("invalid_response", response.status, null);
            }
            return {
                ok: true,
                kind: "saved",
                status: response.status,
                data: data || {},
                message: "",
                fieldErrors: {}
            };
        }
        const message = (
            data && typeof data === "object" && typeof data.error === "string"
                ? data.error
                : ""
        );
        return failure(kindForStatus(response.status), response.status, data, message);
    }

    function notify(options, state) {
        if (options && typeof options.onStateChange === "function") {
            try {
                options.onStateChange(state);
            } catch (error) {
                // A UI callback must never break the request lifecycle.
            }
        }
    }

    function submitEdit(edit, options = {}) {
        const key = requestKey(edit);
        if (inFlight.has(key)) return inFlight.get(key);
        const fetchImpl = options.fetch || global.fetch;
        if (typeof fetchImpl !== "function") {
            return Promise.resolve(failure("network", 0, null));
        }
        notify(options, "submitting");
        const request = (async () => {
            try {
                let response;
                try {
                    response = await fetchImpl.call(global, options.endpoint || EDIT_ENDPOINT, {
                        method: "POST",
                        headers: buildHeaders(),
                        body: serializeEditRequest(edit),
                        credentials: "same-origin",
                        keepalive: true
                    });
                } catch (error) {
                    return failure("network", 0, null);
                }
                return await parseEditResponse(response);
            } finally {
                inFlight.delete(key);
                notify(options, "idle");
            }
        })();
        inFlight.set(key, request);
        return request;
    }

    function isSubmitting(edit) {
        return inFlight.has(requestKey(edit));
    }

    global.ScoutEditRequest = {
        EDIT_ENDPOINT,
        CSRF_HEADER,
        DEFAULT_MESSAGES,
        csrfToken,
        buildHeaders,
        serializeEditRequest,
        parseEditResponse,
        submitEdit,
        isSubmitting
    };
})(window);
