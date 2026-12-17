(function (global) {
    "use strict";

    const DEFAULT_LIMIT = 20;

    function normalizeFilters(filters) {
        const source = filters && typeof filters === "object" ? filters : {};
        const text = (key, fallback) => (
            typeof source[key] === "string" && source[key].trim()
                ? source[key].trim()
                : fallback
        );
        return {
            country: text("country", "all"),
            topic: text("topic", "all"),
            type: text("type", "any"),
            difficulty: typeof source.difficulty === "string"
                ? source.difficulty.trim()
                : "",
            sort: typeof source.sort === "string"
                ? source.sort.trim()
                : ""
        };
    }

    function captureState(input = {}) {
        const filters = normalizeFilters(input.filters);
        const cursorHistory = (
            Array.isArray(input.cursorHistory) && input.cursorHistory.length
                ? input.cursorHistory.slice()
                : [null]
        );
        const currentCursor = cursorHistory[cursorHistory.length - 1] ?? null;
        const paging = (
            input.paging && typeof input.paging === "object"
                ? { ...input.paging }
                : {}
        );
        const limit = Number(
            input.limit !== undefined && input.limit !== null
                ? input.limit
                : (input.paging && input.paging.limit)
        );
        return {
            filters,
            cursorHistory,
            currentCursor,
            currentPage: Number.isInteger(input.currentPage)
                ? Math.max(0, input.currentPage)
                : 0,
            paging,
            context: typeof input.context === "string" ? input.context : "",
            live: Boolean(input.live),
            limit: Number.isFinite(limit) && limit > 0
                ? Math.floor(limit)
                : DEFAULT_LIMIT
        };
    }

    function buildRefreshUrl(stateInput) {
        const state = captureState(stateInput);
        const params = new URLSearchParams({
            country: state.filters.country,
            topic: state.filters.topic,
            type: state.filters.type,
            meta: "1",
            limit: String(state.limit)
        });
        if (state.filters.difficulty) {
            params.set("difficulty", state.filters.difficulty);
        }
        if (state.filters.sort) {
            params.set("sort", state.filters.sort);
        }
        if (
            state.currentCursor !== null &&
            state.currentCursor !== undefined &&
            state.currentCursor !== ""
        ) {
            params.set("cursor", String(state.currentCursor));
        }
        if (state.live) params.set("live", "1");
        return `/api/tasks/?${params}`;
    }

    function mergeUpdatedTask(tasks, updatedTask) {
        if (!Array.isArray(tasks)) return [];
        const result = tasks.map(task => (
            task && typeof task === "object" ? { ...task } : task
        ));
        if (
            !updatedTask ||
            typeof updatedTask !== "object" ||
            !updatedTask.qid ||
            !updatedTask.taskType
        ) {
            return result;
        }
        const index = result.findIndex(task => (
            task &&
            task.qid === updatedTask.qid &&
            task.taskType === updatedTask.taskType
        ));
        if (index === -1) return result;
        result[index] = { ...result[index], ...updatedTask };
        return result;
    }

    function applyUpdatedTasks(tasks, updatedTasks) {
        const overrides = (
            Array.isArray(updatedTasks)
                ? updatedTasks
                : updatedTasks
                    ? [updatedTasks]
                    : []
        );
        return overrides.reduce(
            (current, task) => mergeUpdatedTask(current, task),
            Array.isArray(tasks) ? tasks : []
        );
    }

    function normalizeResponse(data, state) {
        if (Array.isArray(data)) {
            return {
                tasks: data,
                paging: {
                    total: data.length,
                    cursor: state.currentCursor,
                    nextCursor: null,
                    capped: false,
                    sampled: false,
                    discovering: false
                }
            };
        }
        const tasks = (
            data && Array.isArray(data.tasks) ? data.tasks : []
        );
        return {
            tasks,
            paging: {
                total: (
                    data && typeof data.total === "number"
                        ? data.total
                        : tasks.length
                ),
                cursor: state.currentCursor,
                nextCursor: data ? (data.nextCursor ?? null) : null,
                capped: Boolean(data && data.capped),
                sampled: Boolean(data && data.sampled),
                discovering: Boolean(data && data.discovering)
            }
        };
    }

    async function fetchFilteredResults(options = {}) {
        const state = captureState(options.state || {});
        const url = buildRefreshUrl(state);
        const fetchImpl = (
            typeof options.fetchImpl === "function"
                ? options.fetchImpl
                : (typeof global.fetch === "function"
                    ? global.fetch.bind(global)
                    : null)
        );
        if (!fetchImpl) {
            return {
                ok: false,
                status: 0,
                error: "Fetch is unavailable.",
                url,
                state
            };
        }
        try {
            const response = await fetchImpl(url, {
                method: "GET",
                headers: { Accept: "application/json" }
            });
            let data = null;
            if (response && typeof response.json === "function") {
                try {
                    data = await response.json();
                } catch (error) {
                    data = null;
                }
            }
            if (!response || !response.ok || !data || data.error) {
                return {
                    ok: false,
                    status: response ? response.status : 0,
                    error: (
                        (data && data.error) ||
                        `Request failed (${response ? response.status : 0}).`
                    ),
                    url,
                    state
                };
            }
            const normalized = normalizeResponse(data, state);
            const tasks = applyUpdatedTasks(
                normalized.tasks,
                options.updatedTasks || options.updatedTask
            );
            return {
                ok: true,
                status: response.status,
                url,
                state,
                tasks,
                paging: normalized.paging,
                context: state.context,
                cursorHistory: state.cursorHistory.slice(),
                currentPage: state.currentPage,
                filters: { ...state.filters }
            };
        } catch (error) {
            return {
                ok: false,
                status: 0,
                error: error && error.message
                    ? error.message
                    : "Request failed.",
                url,
                state
            };
        }
    }

    async function refreshFilteredResults(options = {}) {
        return fetchFilteredResults(options);
    }

    global.ScoutResultsRefresh = {
        captureState,
        buildRefreshUrl,
        mergeUpdatedTask,
        applyUpdatedTasks,
        fetchFilteredResults,
        refreshFilteredResults
    };
})(window);
