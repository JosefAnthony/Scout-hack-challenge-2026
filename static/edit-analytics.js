(function (global) {
    "use strict";

    const EDITOR_EVENTS = Object.freeze([
        "editor_opened",
        "editor_cancelled",
        "editor_submitted",
        "editor_succeeded",
        "editor_already_resolved",
        "editor_conflicted",
        "editor_failed"
    ]);
    const EVENT_SET = new Set(EDITOR_EVENTS);
    const TASK_TYPE_PATTERN = /^[a-z][a-z0-9_]{0,63}$/;

    let activeRecorder = null;

    function normalizeTaskType(taskType) {
        if (typeof taskType !== "string") return "";
        const trimmed = taskType.trim();
        return TASK_TYPE_PATTERN.test(trimmed) ? trimmed : "";
    }

    function buildEventPayload(eventName, taskType) {
        if (typeof eventName !== "string" || !EVENT_SET.has(eventName)) {
            return null;
        }
        const safeTaskType = normalizeTaskType(taskType);
        if (!safeTaskType) return null;
        // Only the event name and catalog task type are ever emitted.
        return {
            event: eventName,
            taskType: safeTaskType
        };
    }

    function defaultEditEventRecorder(payload) {
        if (typeof global.fetch !== "function") return;
        try {
            const request = global.fetch("/api/tasks/editor-events", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload),
                credentials: "omit",
                referrerPolicy: "no-referrer",
                keepalive: true
            });
            if (request && typeof request.catch === "function") {
                request.catch(function () {});
            }
        } catch (error) {
            // Analytics is best-effort and must never block editing.
        }
    }

    function createFakeEditEventRecorder() {
        const events = [];
        return {
            events: events,
            record: function (payload) {
                events.push({ ...payload });
            },
            clear: function () {
                events.length = 0;
            }
        };
    }

    function setEditEventRecorder(recorder) {
        const previous = activeRecorder;
        const valid = (
            typeof recorder === "function" ||
            (recorder && typeof recorder.record === "function")
        );
        activeRecorder = valid ? recorder : null;
        return previous;
    }

    function resetEditEventRecorder() {
        activeRecorder = null;
    }

    function recordEditEvent(eventName, taskType) {
        const payload = buildEventPayload(eventName, taskType);
        if (!payload) return null;
        const recorder = activeRecorder || defaultEditEventRecorder;
        try {
            if (typeof recorder === "function") {
                recorder(payload);
            } else if (recorder && typeof recorder.record === "function") {
                recorder.record(payload);
            }
        } catch (error) {
            // Never surface analytics failures to editors.
        }
        return payload;
    }

    global.ScoutEditAnalytics = {
        EVENTS: EDITOR_EVENTS,
        EDITOR_EVENTS: EDITOR_EVENTS,
        buildEventPayload: buildEventPayload,
        createFakeEditEventRecorder: createFakeEditEventRecorder,
        setEditEventRecorder: setEditEventRecorder,
        resetEditEventRecorder: resetEditEventRecorder,
        recordEvent: recordEditEvent
    };
})(window);
