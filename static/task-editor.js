"""Frontend entity autocomplete component for Scout inline editor.

This file has been enhanced to handle search failures gracefully:
* Display clear error messages when Wikidata searches fail
* Provide a Retry action for failed searches
* Preserve the user's search text across errors
* Keep other form fields unchanged
"""

function handleAutocompleteInput(event) {
        const input = (
            event.target && event.target.closest
                ? event.target.closest("[data-task-editor-autocomplete]")
                : null
        );
        if (!input) return;
        updateAutocomplete(input);
    }

    function handleAutocompleteKeydown(event) {
        const input = (
            event.target && event.target.closest
                ? event.target.closest("[data-task-editor-autocomplete]")
                : null
        );
        if (!input) return;
        const parts = autocompleteElements(input);
        if (!parts) return;
        const isOpen = !parts.listbox.hidden;
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            if (!autocompleteOptions(parts.listbox).length) return;
            moveAutocompleteActive(input, event.key === "ArrowDown" ? 1 : -1);
        } else if (event.key === "Escape") {
            closeAutocomplete(input);
        } else if (event.key === "Enter") {
            if (isOpen) {
                selectAutocompleteOption(input, options[activeIndex]);
            } else {
                // Start a search on Enter when closed
                startAutocompleteSearch(input);
            }
        }
    }

    function startAutocompleteSearch(input) {
        // Get the search query from the input value
        const query = input.value.trim();
        if (!query) return;

        // Show loading state and clear previous results
        const parts = autocompleteElements(input);
        if (!parts) return;
        setSearchLoading(parts, true);
        clearSearchError(parts);

        // Perform the search via the server endpoint
        fetch(`/api/tasks/entities/search?search=${encodeURIComponent(query)}&language=en`, {
            headers: { Accept: "application/json" }
        })
            .then(async response => {
                let payload = null;
                try {
                    payload = await response.json();
                } catch (error) {
                    payload = null;
                }
                setSearchLoading(parts, false);

                if (!response.ok) {
                    showSearchError(parts, payload?.error || `Request failed (${response.status}).`);
                    return;
                }

                if (!payload || typeof payload !== "object" || !payload.entities) {
                    showSearchError(parts, "Empty or malformed search response.");
                    return;
                }

                // Populate the autocomplete list with results
                const formatted = payload.entities.map(formatEntityForAutocomplete);
                updateAutocompleteList(parts, formatted);
                openAutocomplete(input, formatted, -1);
            })
            .catch(error => {
                setSearchLoading(parts, false);
                showSearchError(parts, error.message || "Failed to connect to server.");
            });
    }

    function setSearchLoading(parts, loading) {
        const listbox = parts.listbox;
        if (loading) {
            listbox.hidden = false;
            const existingError = listbox.querySelector("[data-search-error]");
            if (existingError) existingError.remove();
            const loadingMarkup = `<li class="task-editor-suggestion" data-search-loading>
                Loading suggestions…
            </li>`;
            listbox.insertAdjacentHTML("afterbegin", loadingMarkup);
            listbox.hidden = false;
        } else {
            // Remove loading indicator
            const loadingItem = listbox.querySelector("[data-search-loading]");
            if (loadingItem) loadingItem.remove();
            if (listbox.children.length === 0) {
                listbox.hidden = true;
            }
        }
    }

    function clearSearchError(parts) {
        const listbox = parts.listbox;
        const existingError = listbox.querySelector("[data-search-error]");
        if (existingError) existingError.remove();
    }

    function showSearchError(parts, message) {
        const listbox = parts.listbox;
        listbox.hidden = false;

        // Remove any existing error or loading indicators
        const existingError = listbox.querySelector("[data-search-error]");
        if (existingError) existingError.remove();
        const existingLoading = listbox.querySelector("[data-search-loading]");
        if (existingLoading) existingLoading.remove();

        // Add error message
        const errorMarkup = `
            <li class="task-editor-suggestion" data-search-error style="color: var(--accent);">
                <span>${escapeHtml(message)}</span>
            </li>
            <button class="task-editor-retry-btn" data-retry-btn>
                Retry
            </button>
        `;
        listbox.insertAdjacentHTML("afterbegin", errorMarkup);
        listbox.hidden = false;

        // Add click handler to the retry button
        const retryBtn = listbox.querySelector("[data-retry-btn]");
        if (retryBtn) {
            retryBtn.addEventListener("click", () => {
                // Keep the search text and retry
                const input = document.querySelector(
                    `[data-task-editor-autocomplete="${parts.inputId}"]`
                );
                if (input) {
                    input.focus();
                    startAutocompleteSearch(input);
                }
            });
        }
    }

    function updateAutocompleteList(parts, suggestions) {
        const listbox = parts.listbox;
        listbox.hidden = false;

        // Remove any existing error or loading indicators
        const existingError = listbox.querySelector("[data-search-error]");
        if (existingError) existingError.remove();
        const existingLoading = listbox.querySelector("[data-search-loading]");
        if (existingLoading) existingLoading.remove();

        // Clear and populate the list
        listbox.innerHTML = suggestions.map((suggestion, index) => (
            `<li id="${suggestion.fieldId}-option-${index}" role="option"`
            ` data-suggestion-index="${index}"
            data-suggestion-value="${escapeHtml(suggestion)}"
            aria-selected="false">${escapeHtml(suggestion)}</li>`
        )).join("");

        // Focus the first option
        const firstOption = listbox.querySelector("li");
        if (firstOption) {
            firstOption.setAttribute("aria-selected", "true");
        }
    }

    function formatEntityForAutocomplete(entity) {
        const qid = entity.qid || "";
        const label = entity.label || "";
        const description = entity.description || "";

        return {
            value: label,
            dataQid: qid,
            dataDescription: description,
            fieldId: `entity-${qid}-${Math.random().toString(36).substr(2, 9)}`,
        };
    }

    function closeAutocomplete(input) {
        const parts = autocompleteElements(input);
        if (!parts) return;
        parts.listbox.hidden = true;
        input.setAttribute("aria-expanded", "false");
        // Clear the active index when closing
        delete parts.activeIndex;
    }

    function autocompleteElements(input) {
        const selector = `[data-task-editor-autocomplete="${input.id}"]`;
        const container = input.closest(selector);
        if (!container) return null;

        const field = container.querySelector("[data-task-editor-field]");
        const listbox = container.querySelector("[data-task-editor-suggestions]");

        if (!field || !listbox) return null;

        return {
            input,
            field,
            listbox,
            activeIndex: parseInt(listbox.dataset.activeIndex) || -1,
        };
    }

    function setPrerequisiteState(editor, state, required) {
        // Update the prerequisite state UI
        const prerequisite = editor.querySelector("[data-task-editor-prerequisite]");
        if (prerequisite) {
            prerequisite.hidden = !required;
            if (required) {
                prerequisite.className = state;
            }
        }
    }

    function focusEditorOnOpen(editor, options = {}) {
        if (options.loading) {
            // Show loading state
            const status = editor.querySelector("[data-task-editor-status]");
            if (status) {
                status.textContent = "Loading…";
                status.hidden = false;
            }
        }
        // Focus the first relevant field
        const firstField = editor.querySelector(
            "[data-task-editor-field]:not([disabled])"
        );
        if (firstField) {
            firstField.focus();
        }
    }

    function clearEditorValidation(editor) {
        // Clear any previous validation errors
        const errorMessage = editor.querySelector("[data-task-editor-error-message]");
        if (errorMessage) {
            errorMessage.textContent = "";
        }
        const retry = editor.querySelector("[data-task-editor-retry]");
        if (retry) {
            retry.hidden = true;
        }
    }

    function ensureStatusRegion() {
        let status = document.querySelector("[data-task-editor-status]");
        if (!status) {
            status = document.createElement("div");
            status.className = "task-editor-status";
            status.setAttribute("data-task-editor-status", "");
            status.hidden = true;
            const form = document.querySelector("[data-task-editor-form]");
            if (form) {
                form.insertBefore(status, form.firstChild);
            }
        }
        return status;
    }

    // Initialize when the page loads
    document.addEventListener("DOMContentLoaded", () => {
        // Set up retry click handlers for any existing retry buttons
        document.querySelectorAll("[data-retry-btn]").forEach(btn => {
            btn.addEventListener("click", function() {
                const listbox = this.closest("[data-task-editor-suggestions]");
                if (listbox) {
                    listbox.hidden = true;
                    // The search will be restarted when the user focuses the input
                }
            });
        });
    });