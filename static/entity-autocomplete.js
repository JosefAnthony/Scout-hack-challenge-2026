/*
 * Shared Wikidata entity autocomplete for Scout's inline editors.
 *
 * A task-type form uses it by declaring a field with type "entity". The
 * field renders a search combobox, suggestions with label, description and
 * QID, and a selected-entity summary. The selected QID is stored in a hidden
 * input named after the field, so the shared form scaffold validates and
 * submits it like any other value.
 */
(function (global) {
    "use strict";

    const API_URL = "https://www.wikidata.org/w/api.php";
    const MIN_QUERY_LENGTH = 2;
    const DEBOUNCE_MS = 250;
    const RESULT_LIMIT = 7;
    const QID_PATTERN = /^Q[1-9][0-9]*$/;

    function escapeHtml(value) {
        return String(value ?? "").replace(/[&<>"']/g, ch => ({
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            '"': "&quot;",
            "'": "&#39;"
        }[ch]));
    }

    function searchLanguage() {
        const lang = (document.documentElement.lang || "en").toLowerCase();
        return /^[a-z]{2,3}(-[a-z0-9]+)*$/.test(lang) ? lang : "en";
    }

    function searchUrl(query, language = searchLanguage()) {
        const params = new URLSearchParams({
            action: "wbsearchentities",
            format: "json",
            origin: "*",
            type: "item",
            limit: String(RESULT_LIMIT),
            language,
            uselang: language,
            search: query
        });
        return `${API_URL}?${params.toString()}`;
    }

    async function searchEntities(query, options = {}) {
        const text = String(query ?? "").trim();
        if (text.length < MIN_QUERY_LENGTH) return [];
        const fetchImpl = options.fetch || global.fetch.bind(global);
        const response = await fetchImpl(searchUrl(text, options.language), {
            headers: { Accept: "application/json" },
            signal: options.signal
        });
        if (!response.ok) {
            throw new Error(`Wikidata search failed (${response.status}).`);
        }
        const data = await response.json();
        return (Array.isArray(data.search) ? data.search : [])
            .filter(item => item && QID_PATTERN.test(item.id || ""))
            .map(item => ({
                id: item.id,
                label: (item.display && item.display.label && item.display.label.value) ||
                    item.label || item.id,
                description: (
                    item.display && item.display.description &&
                    item.display.description.value
                ) || item.description || ""
            }));
    }

    function markup(field, fieldId, describedBy, requiredAttrs) {
        const name = escapeHtml(field.name);
        const listId = `${fieldId}-suggestions`;
        const value = QID_PATTERN.test(String(field.value || ""))
            ? String(field.value)
            : "";
        const selectedLabel = escapeHtml(field.selectedLabel || value);
        return (
            `<div class="entity-autocomplete" data-entity-autocomplete>` +
            `<input id="${fieldId}" type="search" class="entity-autocomplete-input" ` +
            `role="combobox" aria-autocomplete="list" aria-expanded="false" ` +
            `aria-controls="${listId}" autocomplete="off" spellcheck="false" ` +
            `placeholder="${escapeHtml(field.placeholder || "Search Wikidata")}" ` +
            `data-entity-autocomplete-search` +
            `${describedBy ? ` aria-describedby="${describedBy}"` : ""}>` +
            `<input type="hidden" name="${name}" value="${escapeHtml(value)}" ` +
            `data-entity-autocomplete-value${requiredAttrs}>` +
            `<input type="hidden" name="${name}Label" ` +
            `value="${value ? selectedLabel : ""}" data-entity-autocomplete-label>` +
            `<ul class="entity-autocomplete-list" id="${listId}" role="listbox" ` +
            `data-entity-autocomplete-list hidden></ul>` +
            `<p class="entity-autocomplete-status" role="status" aria-live="polite" ` +
            `data-entity-autocomplete-status></p>` +
            `<div class="entity-autocomplete-selected" data-entity-autocomplete-selected` +
            `${value ? "" : " hidden"}>` +
            `<span>Selected: <strong data-entity-autocomplete-selected-label>` +
            `${selectedLabel}</strong> <code data-entity-autocomplete-selected-qid>` +
            `${escapeHtml(value)}</code></span>` +
            `<button type="button" class="entity-autocomplete-replace" ` +
            `data-entity-autocomplete-replace>Replace</button>` +
            `</div>` +
            `</div>`
        );
    }

    function parts(root) {
        return {
            root,
            search: root.querySelector("[data-entity-autocomplete-search]"),
            hidden: root.querySelector("[data-entity-autocomplete-value]"),
            hiddenLabel: root.querySelector("[data-entity-autocomplete-label]"),
            list: root.querySelector("[data-entity-autocomplete-list]"),
            status: root.querySelector("[data-entity-autocomplete-status]"),
            selected: root.querySelector("[data-entity-autocomplete-selected]"),
            selectedLabel: root.querySelector("[data-entity-autocomplete-selected-label]"),
            selectedQid: root.querySelector("[data-entity-autocomplete-selected-qid]")
        };
    }

    function closeList(p) {
        p.list.hidden = true;
        p.list.replaceChildren();
        p.search.setAttribute("aria-expanded", "false");
        p.search.removeAttribute("aria-activedescendant");
    }

    function renderSuggestions(p, results) {
        p.list.replaceChildren();
        p.root.__entityResults = results;
        results.forEach((item, index) => {
            const option = document.createElement("li");
            option.id = `${p.list.id}-${index}`;
            option.className = "entity-autocomplete-option";
            option.setAttribute("role", "option");
            option.setAttribute("aria-selected", "false");
            option.dataset.entityId = item.id;
            const label = document.createElement("span");
            label.className = "entity-autocomplete-option-label";
            label.textContent = item.label;
            const qid = document.createElement("code");
            qid.textContent = item.id;
            const description = document.createElement("span");
            description.className = "entity-autocomplete-option-description";
            description.textContent = item.description || "No description";
            option.append(label, " ", qid, description);
            p.list.appendChild(option);
        });
        const open = results.length > 0;
        p.list.hidden = !open;
        p.search.setAttribute("aria-expanded", open ? "true" : "false");
        p.status.textContent = open
            ? `${results.length} suggestion${results.length === 1 ? "" : "s"} available.`
            : "No matching Wikidata items.";
    }

    function select(root, entity) {
        const p = parts(root);
        p.hidden.value = entity.id;
        p.hiddenLabel.value = entity.label || entity.id;
        p.selectedLabel.textContent = entity.label || entity.id;
        p.selectedQid.textContent = entity.id;
        p.selected.hidden = false;
        p.search.value = "";
        p.status.textContent = `Selected ${entity.label || entity.id} (${entity.id}).`;
        closeList(p);
        p.hidden.dispatchEvent(new Event("change", { bubbles: true }));
    }

    function clear(root) {
        const p = parts(root);
        p.hidden.value = "";
        p.hiddenLabel.value = "";
        p.selected.hidden = true;
        p.selectedLabel.textContent = "";
        p.selectedQid.textContent = "";
        p.status.textContent = "Selection cleared. Search for a replacement.";
        p.hidden.dispatchEvent(new Event("change", { bubbles: true }));
    }

    function setActive(p, index) {
        const options = Array.from(p.list.querySelectorAll("[role=option]"));
        if (!options.length) return;
        const next = (index + options.length) % options.length;
        options.forEach((option, i) => {
            option.setAttribute("aria-selected", i === next ? "true" : "false");
            option.classList.toggle("is-active", i === next);
        });
        p.search.setAttribute("aria-activedescendant", options[next].id);
        p.root.__entityActive = next;
    }

    function runSearch(root) {
        const p = parts(root);
        const query = p.search.value.trim();
        if (root.__entityAbort) root.__entityAbort.abort();
        if (query.length < MIN_QUERY_LENGTH) {
            closeList(p);
            p.status.textContent = query
                ? `Type at least ${MIN_QUERY_LENGTH} characters to search.`
                : "";
            return Promise.resolve([]);
        }
        const controller = typeof AbortController === "function"
            ? new AbortController()
            : null;
        root.__entityAbort = controller;
        p.status.textContent = "Searching Wikidata…";
        return api.searchEntities(query, { signal: controller && controller.signal })
            .then(results => {
                if (p.search.value.trim() !== query) return results;
                root.__entityActive = -1;
                renderSuggestions(p, results);
                return results;
            })
            .catch(error => {
                if (error && error.name === "AbortError") return [];
                closeList(p);
                p.status.textContent = "Could not search Wikidata. Please try again.";
                return [];
            });
    }

    function bind() {
        if (global.__scoutEntityAutocompleteBound) return;
        global.__scoutEntityAutocompleteBound = true;

        document.addEventListener("input", event => {
            const search = event.target.closest &&
                event.target.closest("[data-entity-autocomplete-search]");
            if (!search) return;
            const root = search.closest("[data-entity-autocomplete]");
            clearTimeout(root.__entityTimer);
            root.__entityTimer = setTimeout(() => runSearch(root), api.debounceMs);
        });

        document.addEventListener("keydown", event => {
            const search = event.target.closest &&
                event.target.closest("[data-entity-autocomplete-search]");
            if (!search) return;
            const root = search.closest("[data-entity-autocomplete]");
            const p = parts(root);
            const open = !p.list.hidden;
            if (event.key === "ArrowDown" || event.key === "ArrowUp") {
                if (!open) return;
                event.preventDefault();
                const current = root.__entityActive ?? -1;
                setActive(p, current + (event.key === "ArrowDown" ? 1 : -1));
            } else if (event.key === "Enter") {
                if (!open) return;
                event.preventDefault();
                const results = root.__entityResults || [];
                const index = root.__entityActive >= 0 ? root.__entityActive : 0;
                if (results[index]) select(root, results[index]);
            } else if (event.key === "Escape" && open) {
                event.preventDefault();
                event.stopPropagation();
                closeList(p);
            }
        }, true);

        document.addEventListener("mousedown", event => {
            const option = event.target.closest &&
                event.target.closest("[data-entity-autocomplete] [role=option]");
            if (option) event.preventDefault();
        });

        document.addEventListener("click", event => {
            const option = event.target.closest &&
                event.target.closest("[data-entity-autocomplete] [role=option]");
            if (option) {
                const root = option.closest("[data-entity-autocomplete]");
                const results = root.__entityResults || [];
                const entity = results.find(item => item.id === option.dataset.entityId);
                if (entity) select(root, entity);
                return;
            }
            const replace = event.target.closest &&
                event.target.closest("[data-entity-autocomplete-replace]");
            if (replace) {
                const root = replace.closest("[data-entity-autocomplete]");
                clear(root);
                parts(root).search.focus({ preventScroll: true });
                return;
            }
            document.querySelectorAll("[data-entity-autocomplete]").forEach(root => {
                if (!root.contains(event.target)) closeList(parts(root));
            });
        });
    }

    const api = {
        API_URL,
        MIN_QUERY_LENGTH,
        QID_PATTERN,
        debounceMs: DEBOUNCE_MS,
        searchUrl,
        searchEntities,
        markup,
        select,
        clear,
        runSearch,
        isQid: value => QID_PATTERN.test(String(value ?? ""))
    };

    global.ScoutEntityAutocomplete = api;
    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", bind);
    } else {
        bind();
    }
})(window);
