/*
 * Shared entity autocomplete component for Scout inline editor.
 *
 * Provides a reusable searchable dropdown for selecting Wikidata entities.
 * Used by task types such as missing_genre, missing_place_of_birth, etc.
 *
 * Features:
 * - Debounced search via /api/tasks/entities/search
 * - Suggestions with labels, descriptions, and QIDs
 * - Keyboard navigation (Arrow Up/Down, Enter, Escape)
 * - Mouse click selection
 * - Loading, no-results, and error states
 * - Accessible ARIA patterns
 * - Search text preserved on error with Retry action
 * - Other form fields unchanged
 */

(function () {
  "use strict";

  // ---------- Helpers ----------

  function $(selector, root = document) {
    return root.querySelector(selector);
  }
  function $$(selectors, root = document) {
    return root.querySelectorAll(selectors);
  }

  function escapeHtml(text) {
    if (text == null) return "";
    return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  }

  // Debounce a function: only call it after `delay` ms of no calls.
  function debounce(fn, delay) {
    let timeout;
    return function (...args) {
      clearTimeout(timeout);
      timeout = setTimeout(() => fn.apply(this, args), delay);
    };
  }

  // ---------- State management per editor ----------

  const editorStates = new Map(); // editor -> state

  function getEditorState(editor) {
    if (!editorStates.has(editor)) {
      editorStates.set(editor, {
        query: "",
        suggestions: [],
        activeIndex: -1,
        loading: false,
        error: null,
      });
    }
    return editorStates.get(editor);
  }

  function clearEditorState(editor) {
    editorStates.delete(editor);
  }

  // ---------- UI builder ----------

  function renderSuggestion(suggestion, fieldId) {
    const qid = suggestion.dataQid || "";
    const label = escapeHtml(suggestion.value || "");
    const description = suggestion.dataDescription
      ? `<span class="suggestion-description">${escapeHtml(
          suggestion.dataDescription
        )}</span>`
      : "";
    return `<li
      role="option"
      data-suggestion-index="${suggestion.fieldId ? suggestion.fieldId : ""}"
      data-suggestion-value="${escapeHtml(
        suggestion.dataQid || qid
      )}"
      aria-selected="false"
      tabindex="0"
    >
      ${escapeHtml(label)}
      ${description}
    </li>`;
  }

  function renderListbox(suggestions, hasError, errorMessage, isLoading) {
    const loadingCls = isLoading ? " task-editor-suggestions--loading" : "";
    const errorCls = hasError ? " task-editor-suggestions--error" : "";
    const errorHtml = hasError
      ? `<li role="option" data-search-error style="color: var(--accent);">
         <span>${escapeHtml(errorMessage)}</span>
       </li>
       <button class="task-editor-retry-btn" data-retry-btn>Retry</button>`
      : "";
    const noResultsHtml = suggestions.length === 0 && !isLoading
      ? `<li role="option" data-no-results>
         No entities found. Try a different search term.
       </li>`
      : "";

    return `<ul
      role="listbox"
      class="task-editor-suggestions${loadingCls}${errorCls}"
      data-task-editor-suggestions
      hidden
    >
      ${loadingHtml || ""}
      ${errorHtml}
      ${noResultsHtml}
      ${suggestions
        .map((s, i) => renderSuggestion(s, i))
        .join("")}
    </ul>`;
  }

  function renderTrigger(input) {
    const required = input.required ? " required aria-required="true"" : "";
    const attrs = input.attrs
      ? ` ${input.attrs}`
      : "";
    return `<div
      class="task-editor-field${required}"
      data-task-editor-field>
      <label
        for="${input.id}"
        class="task-editor-field-label"
${input.label ? `aria-label="${escapeHtml(input.label)}"` : ""}
      >${escapeHtml(input.label || "")} ${input.required ? "*" : ""}</label>
      <input
        id="${input.id}"
        name="${input.name || ""}"
        type="${input.type || "text"}"
        autocomplete="off"
        ${attrs}
        placeholder="${escapeHtml(input.placeholder || "")}"
        data-task-editor-autocomplete
      />
    </div>";
  }

  // ---------- Render complete editor widget ----------

  function renderEditor(editor, task, fieldDef) {
    const container = document.createElement("div");
    container.className = "task-editor";

    // Determine if this task type requires entity data
    const requiresEntity = fieldDef && fieldDef.requiresEntityData === true;

    if (requiresEntity) {
      // Build the autocomplete widget
      const input = {
        id: `entity-${task.qid}`,
        name: `entity-${task.qid}`,
        type: "text",
        label: fieldDef && fieldDef.label ? fieldDef.label : "Entity",
        placeholder: "Search for an entity…",
        required: false,
        attrs: "",
      };

      const trigger = renderTrigger(input);

      // Listbox container
      const listbox = document.createElement("div");
      listbox.innerHTML = `
        <ul
          role="listbox"
          class="task-editor-suggestions"
          data-task-editor-suggestions
          hidden
        >
          <li
            role="option"
            data-no-results
            style="color: var(--muted);"
          >
            Type to search for an entity…
          </li>
        </ul>`;

      const autocompleteWrapper = document.createElement("div");
      autocompleteWrapper.className = "task-editor-autocomplete";
      autocompleteWrapper.dataset.taskEditorAutocomplete = "";
      autocompleteWrapper.appendChild(trigger);
      autocompleteWrapper.appendChild(listbox);

      // Status/retry region
      const statusDiv = document.createElement("div");
      statusDiv.className = "task-editor-status";
      statusDiv.dataset.taskEditorStatus = "";
      statusDiv.hidden = true;

      container.appendChild(autocompleteWrapper);
      container.appendChild(statusDiv);

      // Initialize state
      const state = {
        editor,
        inputEl: trigger.querySelector("input"),
        listbox,
        statusDiv,
        timeout: null,
      };
      editorStates.set(editor, { ...state, suggestions: [], query: "" });

      // Wire up events
      initAutocomplete(editor, state);
    } else {
      // Non-entity field - just render a normal input
      const input = {
        id: `field-${task.qid}`,
        name: `field-${task.qid}`,
        type: "text",
        label: fieldDef && fieldDef.label ? fieldDef.label : "Field",
        placeholder: "",
        required: false,
      };
      container.innerHTML = renderTrigger(input);
    }

    return container;
  }

  // ---------- Autocomplete logic ----------

  function initAutocomplete(editor, state) {
    const input = state.inputEl;
    const listbox = state.listbox;
    const statusDiv = state.statusDiv;

    // Debounced search
    const debouncedSearch = debounce(function () {
      performSearch(editor, state, input.value);
    }, 300); // 300ms debounce

    // Keydown handler
    input.addEventListener("keydown", function (e) {
      const key = e.key;

      if (key === "Escape") {
        closeAutocomplete(editor, state);
        return;
      }

      if (key === "ArrowDown") {
        e.preventDefault();
        moveSelection(editor, state, 1);
        return;
      }

      if (key === "ArrowUp") {
        e.preventDefault();
        moveSelection(editor, state, -1);
        return;
      }

      if (key === "Enter") {
        e.preventDefault();
        if (state.activeIndex >= 0 && state.suggestions[state.activeIndex]) {
          selectSuggestion(editor, state, state.activeIndex);
        } else if (state.suggestions.length > 0) {
          // If no selection, first press enters search mode, second press selects
          // For simplicity, just select the first if focused
          selectSuggestion(editor, state, 0);
        } else {
          // Start search if there's a query
          if (state.query.trim()) {
            debouncedSearch();
          }
        }
        return;
      }

      // If typing a query, start debounced search
      if (key.length === 1 || key === "Backspace" || key === "Delete") {
        debouncedSearch();
      }
    });

    // Click outside closes
    input.addEventListener("blur", function () {
      // Small delay to allow click on suggestion
      setTimeout(() => {
        closeAutocomplete(editor, state);
      }, 150);
    });

    // Click on suggestion
    listbox.addEventListener("click", function (e) {
      const target = e.target.closest("li");
      if (!target) return;

      const index = target.dataset.suggestionIndex;
      if (index !== undefined && index !== "") {
        selectSuggestion(editor, state, parseInt(index));
      } else if (target.dataset.noResults) {
        closeAutocomplete(editor, state);
      } else if (target.dataset.retryBtn) {
        retrySearch(editor, state);
      }
    });

    // Click retry button
    listbox.addEventListener("click", function (e) {
      if (e.target.dataset.retryBtn) {
        retrySearch(editor, state);
      }
    });

    // Focus return when closing
    function closeAutocomplete() {
      listbox.hidden = true;
      input.removeAttribute("aria-expanded");
      state.activeIndex = -1;
      state.suggestions = [];
      state.error = null;
      state.loading = false;
      statusDiv.hidden = true;
      // Clear any timeout
      if (state.timeout) {
        clearTimeout(state.timeout);
        state.timeout = null;
      }
    }

    function moveSelection(editor, state, delta) {
      const last = state.suggestions.length - 1;
      state.activeIndex = Math.max(0, Math.min(last, state.activeIndex + delta));
      // Update ARIA
      const lis = listbox.querySelectorAll("li");
      lis.forEach((li, i) => {
        li.setAttribute("aria-selected", i === state.activeIndex ? "true" : "false");
      });
      if (state.activeIndex >= 0 && state.suggestions[state.activeIndex]) {
        // Scroll into view
        const el = lis[state.activeIndex];
        if (el) el.scrollIntoViewIfNeeded ? el.scrollIntoViewIfNeeded() : el.scrollIntoView();
      }
    }

    function performSearch(editor, state, query) {
      const trimmed = query.trim();
      state.query = trimmed;

      if (!trimmed) {
        closeAutocomplete(editor, state);
        return;
      }

      // Show loading state
      state.loading = true;
      statusDiv.hidden = false;
      statusDiv.textContent = "Loading suggestions…";
      listbox.hidden = false;
      // Clear previous suggestions
      state.suggestions = [];
      state.activeIndex = -1;
      listbox.innerHTML = "";

      // Debounced API call
      fetch("/api/tasks/entities/search?search=" + encodeURIComponent(trimmed) + "&language=en", {
        headers: { Accept: "application/json" }
      })
        .then((response) => {
          if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
          }
          return response.json();
        })
        .then((data) => {
          if (!data || !data.entities) {
            throw new Error("Empty response");
          }
          // Format entities
          const formatted = data.entities.map((e) => ({
            value: e.label || "",
            dataQid: e.qid || "",
            dataDescription: e.description || "",
            fieldId: `entity-${e.qid}-${Math.random().toString(36).substr(2, 9)}`,
          }));
          state.suggestions = formatted;
          state.activeIndex = 0;
          renderListbox(formatted, false, null, false);
          openAutocomplete(editor, state);
        })
        .catch((error) => {
          console.error("Autocomplete search error:", error);
          state.error = error.message || "Failed to load suggestions";
          state.loading = false;
          renderListbox([], true, state.error, false);
          openAutocomplete(editor, state);
        });
    }

    function openAutocomplete(editor, state) {
      listbox.hidden = false;
      state.inputEl.setAttribute("aria-expanded", "true");
    }

    function selectSuggestion(editor, state, index) {
      const suggestion = state.suggestions[index];
      if (!suggestion) return;

      // emit the selected entity QID back to the form
      const qidInput = editor.querySelector(
        `[name="entity-${task.qid}"]`
      );
      if (qidInput) {
        qidInput.value = suggestion.dataQid || "";
      }

      // Optionally populate a hidden field or trigger an input event
      const event = new Event("entityselected", { bubbles: true });
      event.entityQid = suggestion.dataQid || "";
      event.entityLabel = suggestion.value || "";
      editor.dispatchEvent(event);

      closeAutocomplete(editor, state);
    }

    function retrySearch(editor, state) {
      // Keep the current query and search again
      state.error = null;
      statusDiv.hidden = true;
      const query = state.query || "";
      performSearch(editor, state, query);
    }

    // Initial render: empty state
    renderListbox([], false, null, false);
  }

  // ---------- Export for use by task forms ----------

  window.ScoutAutocomplete = {
    renderEditor,
    initAutocomplete,
    getEditorState,
    clearEditorState,
  };
})();