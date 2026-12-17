(function (global) {
    "use strict";

    const TASK_TYPE_EDITOR_REGISTRY = {};

    let pendingClose = null;

    function escapeHtml(value) {
        return String(value ?? "").replace(/[&<>"']/g, ch => ({
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            '"': "&quot;",
            "'": "&#39;"
        }[ch]));
    }

    function normalizeLanguageCode(value) {
        if (typeof value !== "string") return "";
        return value.trim();
    }

    function taskLanguageCode(task) {
        if (!task || typeof task !== "object") return "";
        return normalizeLanguageCode(
            task.language ?? task.languageCode ?? task.descriptionLanguage
        );
    }

    function languageName(code) {
        const normalized = normalizeLanguageCode(code);
        if (!normalized) return "";
        try {
            if (typeof Intl !== "undefined" && Intl.DisplayNames) {
                const displayNames = new Intl.DisplayNames(["en"], {
                    type: "language"
                });
                const name = displayNames.of(normalized);
                if (
                    typeof name === "string" &&
                    name &&
                    name.toLowerCase() !== normalized.toLowerCase()
                ) {
                    return name;
                }
            }
        } catch (error) {
            // Fall back to the exact language code when no name is available.
        }
        return normalized;
    }

    function languageDisplayLabel(code) {
        const normalized = normalizeLanguageCode(code);
        if (!normalized) return "";
        const name = languageName(normalized);
        return (
            name && name.toLowerCase() !== normalized.toLowerCase()
                ? `${name} (${normalized})`
                : normalized
        );
    }

    function interfaceLanguageCode() {
        const documentElement = (
            global.document && global.document.documentElement
        );
        const lang = documentElement
            ? documentElement.getAttribute("lang")
            : "";
        return normalizeLanguageCode(lang || "en") || "en";
    }

    function translateMessage(key, params, fallback) {
        const i18n = global.ScoutI18n;
        if (i18n && typeof i18n.t === "function") {
            return i18n.t(key, params || {}, fallback);
        }
        if (typeof fallback === "string" && fallback.trim()) {
            return fallback;
        }
        return "Something went wrong. Please try again.";
    }

    const ERROR_CODE_TRANSLATION_KEYS = {
        validation_error: "errors.validation_error",
        conflict: "errors.conflict",
        already_resolved: "errors.already_resolved",
        upstream_failure: "errors.upstream_failure",
        upstream_timeout: "errors.upstream_timeout",
        upstream_outcome_unknown: "errors.upstream_outcome_unknown",
        invalid_request: "errors.invalid_request",
        invalid_edit: "errors.invalid_edit",
        invalid_csrf: "errors.invalid_csrf",
        feature_disabled: "errors.feature_disabled",
        read_only_mode: "errors.read_only_mode",
        network_timeout: "errors.network_timeout",
        network_error: "errors.network_error",
        unknown: "errors.unknown"
    };

    const FIELD_ERROR_CODE_TRANSLATION_KEYS = {
        label_required: "field_errors.label_required",
        label_invalid: "field_errors.label_invalid",
        action_required: "field_errors.action_required",
        action_invalid: "field_errors.action_invalid",
        hint_invalid: "field_errors.hint_invalid",
        genre_required: "field_errors.genre_required",
        language_invalid: "field_errors.language_invalid",
        statement_required: "field_errors.statement_required",
        qid_invalid: "field_errors.qid_invalid",
        task_type_invalid: "field_errors.task_type_invalid",
        request_invalid: "field_errors.request_invalid",
        changes_invalid: "field_errors.changes_invalid",
        expected_label_invalid: "field_errors.expected_label_invalid",
        topic_invalid: "field_errors.topic_invalid",
        property_invalid: "field_errors.property_invalid",
        task_type_not_applicable: "field_errors.task_type_not_applicable",
        invalid_edit: "field_errors.request_invalid"
    };

    const LEGACY_FIELD_ERROR_CODE_BY_MESSAGE = {
        "Task label is required.": "label_required",
        "Task label must be text.": "label_invalid",
        "What to do is required.": "action_required",
        "What to do must be text.": "action_invalid",
        "Where to look must be text.": "hint_invalid",
        "Enter one genre value.": "genre_required",
        "Choose a valid description language.": "language_invalid",
        "Select a statement to reference.": "statement_required",
        "Invalid qid.": "qid_invalid",
        "Invalid taskType.": "task_type_invalid",
        "Invalid edit request.": "request_invalid",
        "Invalid edit changes.": "changes_invalid",
        "Invalid expected label.": "expected_label_invalid"
    };

    function errorTranslationKey(code, status, outcome) {
        const normalized = typeof code === "string" ? code.trim() : "";
        if (
            normalized === "upstream_failure" &&
            outcome === "unknown"
        ) {
            return ERROR_CODE_TRANSLATION_KEYS.upstream_outcome_unknown;
        }
        if (normalized && ERROR_CODE_TRANSLATION_KEYS[normalized]) {
            return ERROR_CODE_TRANSLATION_KEYS[normalized];
        }
        if (status === 409) return ERROR_CODE_TRANSLATION_KEYS.conflict;
        if (status === 504) return ERROR_CODE_TRANSLATION_KEYS.upstream_timeout;
        if (status === 502 || status === 503) {
            return ERROR_CODE_TRANSLATION_KEYS.upstream_outcome_unknown;
        }
        if (status === 400) return ERROR_CODE_TRANSLATION_KEYS.validation_error;
        if (!status) return ERROR_CODE_TRANSLATION_KEYS.network_error;
        return ERROR_CODE_TRANSLATION_KEYS.unknown;
    }

    function fieldErrorTranslationKey(
        fieldErrorCodes,
        fieldErrors,
        fieldName
    ) {
        const code = (
            fieldErrorCodes &&
            typeof fieldErrorCodes[fieldName] === "string"
                ? fieldErrorCodes[fieldName].trim()
                : ""
        );
        if (code) {
            return FIELD_ERROR_CODE_TRANSLATION_KEYS[code] || "";
        }
        const rawMessage = (
            fieldErrors && typeof fieldErrors[fieldName] === "string"
                ? fieldErrors[fieldName].trim()
                : ""
        );
        const legacyCode = LEGACY_FIELD_ERROR_CODE_BY_MESSAGE[rawMessage];
        return legacyCode
            ? (FIELD_ERROR_CODE_TRANSLATION_KEYS[legacyCode] || "")
            : "";
    }

    function taskRequiresEntityData(task) {
        const registration = getTaskTypeEditor(task && task.taskType);
        return Boolean(registration && registration.requiresEntityData);
    }

    function getTaskTypeEditor(taskType) {
        if (typeof taskType !== "string") return null;
        if (!Object.prototype.hasOwnProperty.call(
            TASK_TYPE_EDITOR_REGISTRY,
            taskType
        )) {
            return null;
        }
        return TASK_TYPE_EDITOR_REGISTRY[taskType];
    }

    function registerTaskTypeEditor(taskType, registration) {
        if (typeof taskType !== "string" || !taskType.trim()) {
            throw new Error("Task type must be a non-empty string.");
        }
        if (!registration || typeof registration !== "object") {
            throw new Error(
                `Editor registration for '${taskType}' must be an object.`
            );
        }
        const rawForm = (
            registration.form ||
            registration.formComponent ||
            (registration.fields ? { fields: registration.fields } : null)
        );
        const fields = (
            rawForm && Array.isArray(rawForm.fields)
                ? rawForm.fields
                : null
        );
        if (!fields || !fields.length) {
            throw new Error(
                `Editor registration for '${taskType}' needs a form with fields.`
            );
        }
        const buildPayload = (
            registration.buildPayload || registration.payloadBuilder
        );
        if (typeof buildPayload !== "function") {
            throw new Error(
                `Editor registration for '${taskType}' needs a payload builder.`
            );
        }
        const successMessage = registration.successMessage;
        if (
            typeof successMessage !== "function" &&
            typeof successMessage !== "string"
        ) {
            throw new Error(
                `Editor registration for '${taskType}' needs a success message.`
            );
        }
        const form = {
            ...rawForm,
            fields: fields.map(field => ({ ...field }))
        };
        const entry = {
            ...registration,
            taskType,
            form,
            formComponent: registration.formComponent || form,
            fields: form.fields,
            buildPayload,
            payloadBuilder: buildPayload,
            successMessage,
            requiresEntityData: Boolean(
                registration.requiresEntityData ||
                registration.requiresEntity ||
                form.requiresEntityData
            ),
            entityPropertyId: (
                registration.entityPropertyId ||
                registration.statementPropertyId ||
                form.entityPropertyId ||
                null
            )
        };
        TASK_TYPE_EDITOR_REGISTRY[taskType] = entry;
        return entry;
    }

    function createCommonTaskFields(actionHelp) {
        return [
            {
                name: "label",
                label: "Task label",
                type: "text",
                required: true,
                requiredMessageKey: "field_errors.label_required",
                help: "Shown as the task title in results."
            },
            {
                name: "action",
                label: "What to do",
                type: "textarea",
                rows: 2,
                required: true,
                requiredMessageKey: "field_errors.action_required",
                help: actionHelp
            },
            {
                name: "hint",
                label: "Where to look",
                type: "textarea",
                rows: 2,
                required: false,
                help: "Optional suggestions for finding a reliable source."
            }
        ];
    }

    function createTaskPayloadBuilder(taskType) {
        return function buildPayload(task, values) {
            return {
                ...task,
                taskType,
                label: values.label || task.qid,
                action: values.action || task.action || "",
                hint: values.hint || null
            };
        };
    }

    function registerDefaultTaskTypeEditors() {
        const definitions = {
            missing_birthdate: {
                label: "Date of birth",
                form: {
                    fields: createCommonTaskFields(
                        "Tell editors which birth date to add and that it " +
                        "needs a reliable source."
                    )
                },
                buildPayload: createTaskPayloadBuilder("missing_birthdate"),
                successMessage: task => translateMessage(
                    "success.missing_birthdate",
                    { qid: task.qid },
                    `Date of birth task guidance saved for ${task.qid}.`
                )
            },
            missing_genre: {
                label: "Genre",
                form: {
                    fields: [
                        {
                            name: "genre",
                            label: "Genre value",
                            type: "autocomplete",
                            required: true,
                            multiple: false,
                            suggestions: [
                                "Afrobeats",
                                "Afro-pop",
                                "Amapiano",
                                "Fuji",
                                "Gospel",
                                "Highlife",
                                "Hip hop",
                                "Jazz",
                                "Jùjú",
                                "R&B"
                            ],
                            help: (
                                "Enter one genre per save (for example, " +
                                "Afrobeats or a genre item ID such as " +
                                "Q1234). Add additional genres in separate " +
                                "submissions. Use the down arrow to browse " +
                                "suggestions."
                            ),
                            requiredMessage: "Enter one genre value.",
                            requiredMessageKey: "field_errors.genre_required"
                        },
                        ...createCommonTaskFields(
                            "Tell editors which genre to add and where to " +
                            "verify it."
                        )
                    ]
                },
                buildPayload: function buildGenrePayload(task, values) {
                    const basePayload = createTaskPayloadBuilder(
                        "missing_genre"
                    )(task, values);
                    const genre = (
                        typeof values.genre === "string"
                            ? values.genre.trim()
                            : ""
                    );
                    // MVP decision: one scalar genre value per submission.
                    return {
                        ...basePayload,
                        genre: genre || null
                    };
                },
                successMessage: task => translateMessage(
                    "success.missing_genre",
                    { qid: task.qid },
                    `Genre task guidance saved for ${task.qid}.`
                )
            },
            missing_description: {
                label: "Description",
                form: {
                    fields: [
                        {
                            name: "language",
                            label: "Description language",
                            type: "language",
                            required: false,
                            help: (
                                "Wikidata descriptions are stored per " +
                                "language. The target language shown here " +
                                "comes from the task metadata."
                            )
                        },
                        ...createCommonTaskFields(
                            "Tell editors what the description should say " +
                            "and which facts it should reflect."
                        )
                    ]
                },
                buildPayload: function buildDescriptionPayload(task, values) {
                    const basePayload = createTaskPayloadBuilder(
                        "missing_description"
                    )(task, values);
                    const language = taskLanguageCode(task);
                    // Submit using the exact target language from task
                    // metadata rather than assuming the interface language.
                    return {
                        ...basePayload,
                        language: language || null
                    };
                },
                successMessage: task => translateMessage(
                    "success.missing_description",
                    { qid: task.qid },
                    `Description task guidance saved for ${task.qid}.`
                )
            },
            missing_reference: {
                label: "References",
                requiresEntityData: true,
                entityPropertyId: "P27",
                form: {
                    fields: [
                        {
                            name: "statement",
                            label: "Statement to reference",
                            type: "select",
                            required: true,
                            prerequisite: true,
                            help: (
                                "Select the statement that should receive " +
                                "the reference."
                            ),
                            requiredMessage: (
                                "Select a statement to reference."
                            ),
                            requiredMessageKey: (
                                "field_errors.statement_required"
                            )
                        },
                        ...createCommonTaskFields(
                            "Tell editors which source should support the " +
                            "selected statement."
                        )
                    ]
                },
                buildPayload: function buildReferencePayload(task, values) {
                    return {
                        ...createTaskPayloadBuilder("missing_reference")(
                            task,
                            values
                        ),
                        statementId: values.statement || null
                    };
                },
                successMessage: task => translateMessage(
                    "success.missing_reference",
                    { qid: task.qid },
                    `Reference task guidance saved for ${task.qid}.`
                )
            },
            missing_official_website: {
                label: "Official website",
                form: {
                    fields: createCommonTaskFields(
                        "Tell editors what counts as an official website " +
                        "and how to verify it."
                    )
                },
                buildPayload: createTaskPayloadBuilder(
                    "missing_official_website"
                ),
                successMessage: task => translateMessage(
                    "success.missing_official_website",
                    { qid: task.qid },
                    `Official website task guidance saved for ${task.qid}.`
                )
            },
            missing_place_of_birth: {
                label: "Place of birth",
                form: {
                    fields: createCommonTaskFields(
                        "Tell editors which place of birth to add and that " +
                        "it needs a reliable source."
                    )
                },
                buildPayload: createTaskPayloadBuilder(
                    "missing_place_of_birth"
                ),
                successMessage: task => translateMessage(
                    "success.missing_place_of_birth",
                    { qid: task.qid },
                    `Place of birth task guidance saved for ${task.qid}.`
                )
            }
        };
        Object.keys(definitions).forEach(taskType => {
            registerTaskTypeEditor(taskType, definitions[taskType]);
        });
    }

    function formProfileForTask(task) {
        const registration = getTaskTypeEditor(task && task.taskType);
        return registration ? registration.form : null;
    }

    function formFieldsForTask(task) {
        const registration = getTaskTypeEditor(task && task.taskType);
        if (!registration) return [];
        return registration.form.fields.map(field => {
            let value = "";
            if (task) {
                if (field.type === "language") {
                    value = taskLanguageCode(task);
                } else if (
                    field.name === "statement" &&
                    task.statementId !== undefined
                ) {
                    value = task.statementId || "";
                } else if (task[field.name] !== undefined) {
                    value = task[field.name] || "";
                }
            }
            return {
                ...field,
                value: value !== undefined && value !== null
                    ? String(value)
                    : (field.value || "")
            };
        });
    }

    function renderLanguageField(field, fieldId, classes, prerequisiteAttrs) {
        const labelId = `${fieldId}-label`;
        const helpId = field.help ? `${fieldId}-help` : "";
        const help = field.help
            ? `<p class="task-editor-field-help" id="${helpId}">` +
              `${escapeHtml(field.help)}</p>`
            : "";
        const code = normalizeLanguageCode(field.value);
        if (!code) {
            return `
            <div class="${classes.join(" ")} task-editor-language-field" data-task-editor-field="${escapeHtml(field.name)}"${prerequisiteAttrs}>
                <p class="task-editor-language-label" id="${labelId}">${escapeHtml(field.label)}</p>
                <div class="task-editor-language task-editor-language-missing" role="group" aria-labelledby="${labelId}" data-task-editor-language data-language-code="">
                    <p data-task-editor-language-missing>Language not specified in task metadata.</p>
                </div>
                ${help}
            </div>`;
        }
        const name = languageName(code);
        const displayLabel = languageDisplayLabel(code);
        const interfaceCode = interfaceLanguageCode();
        const interfaceLabel = languageDisplayLabel(interfaceCode);
        const differs = (
            code.toLowerCase() !== interfaceCode.toLowerCase()
        );
        const mismatch = differs
            ? `<p class="task-editor-language-mismatch" data-task-editor-language-mismatch>The Scout interface is in ${escapeHtml(interfaceLabel)}, which differs from the description language ${escapeHtml(displayLabel)}.</p>`
            : "";
        return `
            <div class="${classes.join(" ")} task-editor-language-field" data-task-editor-field="${escapeHtml(field.name)}"${prerequisiteAttrs}>
                <p class="task-editor-language-label" id="${labelId}">${escapeHtml(field.label)}</p>
                <div class="task-editor-language" role="group" aria-labelledby="${labelId}" data-task-editor-language data-language-code="${escapeHtml(code)}">
                    <p class="task-editor-language-value">
                        <strong data-task-editor-language-name>${escapeHtml(name)}</strong>
                        <code class="task-editor-language-code" data-task-editor-language-code>${escapeHtml(code)}</code>
                    </p>
                    <p class="task-editor-language-guidance" data-task-editor-language-guidance>This description will be saved in ${escapeHtml(displayLabel)} using language code <code>${escapeHtml(code)}</code>.</p>
                    ${mismatch}
                </div>
                ${help}
            </div>`;
    }

    function renderFormField(field, editorAttrId) {
        const fieldId = `${editorAttrId}-${field.name}`;
        const helpId = field.help ? `${fieldId}-help` : "";
        const errorId = `${fieldId}-error`;
        const describedBy = [helpId, errorId].filter(Boolean).join(" ");
        const required = Boolean(field.required);
        const requiredMarkup = required
            ? ' <span class="task-editor-required" aria-hidden="true">*</span>' +
              '<span class="sr-only"> (required)</span>'
            : "";
        const requiredAttrs = required
            ? ' required aria-required="true"'
            : "";
        const describedAttrs = describedBy
            ? ` aria-describedby="${describedBy}"`
            : "";
        const classes = ["task-editor-field"];
        if (field.prerequisite) classes.push("task-editor-prerequisite");
        const prerequisiteAttrs = field.prerequisite
            ? " data-task-editor-prerequisite hidden"
            : "";
        if (field.type === "language") {
            return renderLanguageField(
                field,
                fieldId,
                classes,
                prerequisiteAttrs
            );
        }
        let control;
        let suggestionsMarkup = "";
        if (field.type === "textarea") {
            control = (
                `<textarea id="${fieldId}" name="${field.name}" ` +
                `rows="${field.rows || 2}"${requiredAttrs}${describedAttrs}>` +
                `${escapeHtml(field.value)}</textarea>`
            );
        } else if (field.type === "autocomplete") {
            const suggestions = Array.from(new Set(
                (Array.isArray(field.suggestions) ? field.suggestions : [])
                    .map(item => {
                        if (typeof item === "string") return item.trim();
                        if (item && typeof item === "object") {
                            return String(
                                item.value ?? item.label ?? ""
                            ).trim();
                        }
                        return "";
                    })
                    .filter(Boolean)
            ));
            const listboxId = `${fieldId}-listbox`;
            const inputMarkup = (
                `<input id="${fieldId}" name="${field.name}" type="text" ` +
                `value="${escapeHtml(field.value)}" role="combobox" ` +
                `aria-autocomplete="list" aria-expanded="false" ` +
                `aria-controls="${listboxId}" aria-haspopup="listbox" ` +
                `autocomplete="off" data-task-editor-autocomplete` +
                `${requiredAttrs}${describedAttrs}>`
            );
            const listboxMarkup = (
                `<ul class="task-editor-suggestions" id="${listboxId}" ` +
                `role="listbox" aria-label="${escapeHtml(field.label)} ` +
                `suggestions" data-task-editor-suggestions hidden>` +
                suggestions.map((suggestion, index) => (
                    `<li id="${fieldId}-option-${index}" role="option" ` +
                    `data-suggestion-index="${index}" ` +
                    `data-suggestion-value="${escapeHtml(suggestion)}" ` +
                    `aria-selected="false">${escapeHtml(suggestion)}</li>`
                )).join("") +
                `</ul>`
            );
            control = (
                `<div class="task-editor-autocomplete">` +
                `${inputMarkup}${listboxMarkup}</div>`
            );
        } else if (field.type === "select") {
            const statementAttrs = (
                field.name === "statement"
                    ? " data-task-editor-statement"
                    : ""
            );
            const optionsMarkup = (
                Array.isArray(field.options)
                    ? field.options.map(option => {
                        if (!option || typeof option !== "object") return "";
                        const optionValue = escapeHtml(option.value ?? "");
                        const optionLabel = escapeHtml(option.label ?? option.value ?? "");
                        const selected = (
                            String(option.value ?? "") === String(field.value ?? "")
                                ? " selected"
                                : ""
                        );
                        return (
                            `<option value="${optionValue}"${selected}>` +
                            `${optionLabel}</option>`
                        );
                    }).join("")
                    : ""
            );
            control = (
                `<select id="${fieldId}" name="${field.name}" ` +
                `${statementAttrs.trim()}${requiredAttrs}${describedAttrs}>` +
                `${optionsMarkup}</select>`
            );
        } else {
            control = (
                `<input id="${fieldId}" name="${field.name}" type="text" ` +
                `value="${escapeHtml(field.value)}"${requiredAttrs}` +
                `${describedAttrs}>`
            );
        }
        const help = field.help
            ? `<p class="task-editor-field-help" id="${helpId}">` +
              `${escapeHtml(field.help)}</p>`
            : "";
        return `
            <div class="${classes.join(" ")}" data-task-editor-field="${escapeHtml(field.name)}"${prerequisiteAttrs}>
                <label for="${fieldId}">${escapeHtml(field.label)}${requiredMarkup}</label>
                ${control}
                ${suggestionsMarkup}
                ${help}
                <p class="task-editor-field-error" id="${errorId}" data-field-error="${escapeHtml(field.name)}" role="alert" aria-atomic="true" hidden></p>
            </div>`;
    }

    function renderFormScaffold(task, editorAttrId) {
        const registration = getTaskTypeEditor(task && task.taskType);
        if (!registration) return "";
        const requiresPrerequisite = taskRequiresEntityData(task);
        const fields = formFieldsForTask(task);
        return `
                <form class="task-editor-form" data-task-editor-form data-submitting="false" novalidate${requiresPrerequisite ? " hidden" : ""}>
                    <div class="task-editor-form-error" data-task-editor-form-error role="alert" aria-live="assertive" aria-atomic="true" tabindex="-1" hidden></div>
                    <div class="task-editor-validation" data-task-editor-validation role="alert" aria-live="assertive" aria-atomic="true" tabindex="-1" hidden></div>
                    ${fields.map(field => renderFormField(field, editorAttrId)).join("")}
                    <div class="task-editor-actions">
                        <button type="submit" class="btn-primary task-editor-save" data-task-editor-submit>Save changes</button>
                        <button type="button" class="task-editor-cancel" data-task-editor-cancel>Cancel</button>
                    </div>
                </form>`;
    }

    function editorId(task) {
        const safeQid = String(task.qid || "").replace(
            /[^A-Za-z0-9_-]/g,
            "-"
        );
        const safeType = String(task.taskType || "").replace(
            /[^A-Za-z0-9_-]/g,
            "-"
        );
        return `task-editor-${safeQid}-${safeType}`;
    }

    function triggerMarkup(task) {
        const editorIdValue = editorId(task);
        const label = escapeHtml(task.label || task.qid);
        const taskType = escapeHtml(task.taskType);
        return (
            `<button type="button" class="task-edit" data-task-edit ` +
            `data-task-type="${taskType}" data-task-qid="${escapeHtml(task.qid)}" ` +
            `aria-controls="${escapeHtml(editorIdValue)}" aria-expanded="false" ` +
            `aria-label="Edit task: ${taskType} for ${label}">` +
            "Edit task</button>"
        );
    }

    function editorMarkup(task, options = {}) {
        const editorIdValue = options.editorId || editorId(task);
        const label = escapeHtml(task.label || task.qid);
        const taskType = escapeHtml(task.taskType);
        const editorAttrId = escapeHtml(editorIdValue);
        const registration = getTaskTypeEditor(task.taskType);
        if (!registration) {
            return `
            <section class="task-editor" id="${editorAttrId}" data-task-editor data-task-type="${taskType}" data-task-qid="${escapeHtml(task.qid)}" role="region" tabindex="-1" aria-label="Edit task: ${taskType} for ${label}" aria-labelledby="${editorAttrId}-heading ${editorAttrId}-context" aria-describedby="${editorAttrId}-meta" hidden>
                <h3 class="task-editor-heading" id="${editorAttrId}-heading">Edit task: ${taskType}</h3><span class="sr-only" id="${editorAttrId}-context"> for ${label}</span>
                <p class="task-editor-meta" id="${editorAttrId}-meta"><code>${escapeHtml(task.qid)}</code> · ${escapeHtml(task.property || "")}</p>
                <div class="task-editor-unsupported" data-task-editor-unsupported role="status">
                    Inline editing is not available for task type <code>${taskType}</code>.
                </div>
                <div class="task-editor-actions">
                    <button type="button" class="task-editor-cancel" data-task-editor-cancel>Close</button>
                </div>
            </section>`;
        }
        return `
            <section class="task-editor" id="${editorAttrId}" data-task-editor data-task-type="${taskType}" data-task-qid="${escapeHtml(task.qid)}" role="region" tabindex="-1" aria-label="Edit task: ${taskType} for ${label}" aria-labelledby="${editorAttrId}-heading ${editorAttrId}-context" aria-describedby="${editorAttrId}-meta" hidden>
                <h3 class="task-editor-heading" id="${editorAttrId}-heading">Edit task: ${taskType}</h3><span class="sr-only" id="${editorAttrId}-context"> for ${label}</span>
                <p class="task-editor-meta" id="${editorAttrId}-meta"><code>${escapeHtml(task.qid)}</code> · ${escapeHtml(task.property || "")}</p>
                <div class="task-editor-loading" data-task-editor-loading role="status" aria-live="polite" aria-atomic="true" hidden>
                    <span class="task-editor-spinner" aria-hidden="true"></span>
                    <div>
                        <p class="task-editor-loading-title">Loading task data…</p>
                        <p class="task-editor-loading-detail" data-task-editor-loading-detail>Fetching current Wikidata information.</p>
                    </div>
                </div>
                <div class="task-editor-error" data-task-editor-error role="alert" aria-live="assertive" aria-atomic="true" hidden>
                    <p data-task-editor-error-message>Could not load current Wikidata data for this task.</p>
                    <button type="button" class="task-editor-retry" data-task-editor-retry>Retry</button>
                </div>
                ${renderFormScaffold(task, editorAttrId)}
            </section>`;
    }

    function overlayMarkup() {
        return `
        <div class="task-discard-overlay" data-task-discard-overlay hidden>
            <div class="task-discard-dialog" role="alertdialog" aria-modal="true" aria-labelledby="taskDiscardTitle" aria-describedby="taskDiscardDescription">
                <h2 id="taskDiscardTitle">Discard unsaved changes?</h2>
                <p id="taskDiscardDescription">You have unsaved changes to this task. Closing the editor will discard them.</p>
                <div class="task-discard-actions">
                    <button type="button" class="btn-primary" data-task-discard-continue>Continue editing</button>
                    <button type="button" class="task-discard-danger" data-task-discard-confirm>Discard changes</button>
                </div>
            </div>
        </div>`;
    }

    function trapDiscardDialogFocus(event) {
        if (event.key !== "Tab") return;
        const overlay = document.querySelector("[data-task-discard-overlay]");
        if (!overlay || overlay.hidden) return;
        const focusable = Array.from(
            overlay.querySelectorAll(
                "button, [href], input, select, textarea, " +
                "[tabindex]:not([tabindex='-1'])"
            )
        ).filter(element => (
            !element.disabled &&
            !element.hidden &&
            element.getAttribute("aria-hidden") !== "true"
        ));
        if (!focusable.length) return;
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
        const active = document.activeElement;
        if (event.shiftKey) {
            if (active === first || !overlay.contains(active)) {
                event.preventDefault();
                last.focus({ preventScroll: true });
            }
        } else if (active === last || !overlay.contains(active)) {
            event.preventDefault();
            first.focus({ preventScroll: true });
        }
    }

    function ensureOverlay() {
        let overlay = document.querySelector("[data-task-discard-overlay]");
        if (!overlay) {
            const wrapper = document.createElement("div");
            wrapper.innerHTML = overlayMarkup();
            overlay = wrapper.firstElementChild;
            document.body.appendChild(overlay);
        }
        if (overlay.dataset.scoutBound === "true") return overlay;
        overlay.dataset.scoutBound = "true";
        overlay.addEventListener("click", function (event) {
            if (event.target === overlay) continueEditing();
        });
        const continueButton = overlay.querySelector(
            "[data-task-discard-continue]"
        );
        if (continueButton) {
            continueButton.addEventListener("click", continueEditing);
        }
        const discardButton = overlay.querySelector(
            "[data-task-discard-confirm]"
        );
        if (discardButton) {
            discardButton.addEventListener("click", confirmDiscard);
        }
        document.addEventListener("keydown", trapDiscardDialogFocus);
        return overlay;
    }

    function editorForm(editor) {
        return editor ? editor.querySelector("[data-task-editor-form]") : null;
    }

    function isEditorDirty(editor, task) {
        const form = editorForm(editor);
        if (!form || !task) return false;
        const registration = getTaskTypeEditor(task.taskType);
        const fields = registration ? registration.form.fields : [];
        return fields.some(field => {
            if (field.name === "statement") return false;
            const control = form.elements[field.name];
            if (!control) return false;
            const expected = (
                task[field.name] !== undefined && task[field.name] !== null
                    ? String(task[field.name])
                    : (field.value || "")
            );
            return control.value !== expected;
        });
    }

    function syncEditorFields(editor, task) {
        const form = editorForm(editor);
        if (!form || !task) return;
        const registration = getTaskTypeEditor(task.taskType);
        const fields = registration ? registration.form.fields : [];
        fields.forEach(field => {
            const control = form.elements[field.name];
            if (!control) return;
            if (
                field.name === "statement" &&
                control.hasAttribute("data-task-editor-statement")
            ) {
                return;
            }
            const taskValue = task[field.name];
            control.value = (
                taskValue !== undefined && taskValue !== null
                    ? String(taskValue)
                    : (field.value || "")
            );
            if (control.matches("[data-task-editor-autocomplete]")) {
                closeAutocomplete(control);
            }
        });
        setOutcomeUncertain(editor, false);
    }

    function clearEditorFormAlert(editor) {
        const alert = editor ? editor.querySelector(
            "[data-task-editor-form-error]"
        ) : null;
        if (!alert) return;
        alert.hidden = true;
        alert.textContent = "";
    }

    function showEditorFormAlert(editor, message, options = {}) {
        const alert = editor ? editor.querySelector(
            "[data-task-editor-form-error]"
        ) : null;
        if (!alert) return;
        const text = typeof message === "string" ? message.trim() : "";
        const actionLabel = (
            typeof options.actionLabel === "string"
                ? options.actionLabel.trim()
                : ""
        );
        const guidance = (
            typeof options.guidance === "string"
                ? options.guidance.trim()
                : ""
        );
        const linkLabel = (
            typeof options.linkLabel === "string"
                ? options.linkLabel.trim()
                : ""
        );
        const linkHref = (
            typeof options.linkHref === "string"
                ? options.linkHref.trim()
                : ""
        );
        alert.replaceChildren();
        if (text) {
            const paragraph = document.createElement("p");
            paragraph.textContent = text;
            alert.appendChild(paragraph);
        }
        if (guidance) {
            const guidanceParagraph = document.createElement("p");
            guidanceParagraph.className = "task-editor-form-guidance";
            guidanceParagraph.setAttribute("data-task-editor-guidance", "");
            guidanceParagraph.textContent = guidance;
            alert.appendChild(guidanceParagraph);
        }
        if (linkLabel && linkHref) {
            const link = document.createElement("a");
            link.className = "task-editor-verify-link";
            link.setAttribute("data-task-editor-verify-link", "");
            link.href = linkHref;
            link.target = "_blank";
            link.rel = "noopener";
            link.textContent = linkLabel;
            alert.appendChild(link);
        }
        if (actionLabel && typeof options.onAction === "function") {
            const button = document.createElement("button");
            button.type = "button";
            button.className = "task-editor-reload";
            button.setAttribute("data-task-editor-reload", "");
            button.textContent = actionLabel;
            button.addEventListener("click", function (event) {
                event.preventDefault();
                options.onAction();
            });
            alert.appendChild(button);
        }
        alert.hidden = (
            !text &&
            !guidance &&
            !linkLabel &&
            !actionLabel
        );
        if (!alert.hidden && typeof alert.focus === "function") {
            alert.focus({ preventScroll: true });
        }
    }

    function clearEditorValidation(editor) {
        clearEditorFormAlert(editor);
        const summary = editor ? editor.querySelector(
            "[data-task-editor-validation]"
        ) : null;
        if (summary) {
            summary.hidden = true;
            summary.replaceChildren();
        }
        if (!editor) return;
        Array.from(
            editor.querySelectorAll("[data-task-editor-field]")
        ).forEach(field => {
            field.classList.remove("is-invalid");
            const error = field.querySelector("[data-field-error]");
            if (error) {
                error.hidden = true;
                error.textContent = "";
            }
            const control = field.querySelector("input, textarea, select");
            if (control) {
                control.removeAttribute("aria-invalid");
                control.removeAttribute("aria-errormessage");
            }
        });
    }

    function showValidationSummary(editor, messages, introText) {
        const summary = editor ? editor.querySelector(
            "[data-task-editor-validation]"
        ) : null;
        if (!summary) return;
        summary.replaceChildren();
        const intro = document.createElement("p");
        intro.textContent = (
            introText ||
            translateMessage(
                "errors.validation_summary",
                {},
                "Please fix the following before saving:"
            )
        );
        summary.appendChild(intro);
        const list = document.createElement("ul");
        messages.forEach(message => {
            const item = document.createElement("li");
            item.textContent = message;
            list.appendChild(item);
        });
        summary.appendChild(list);
        summary.hidden = false;
        summary.focus({ preventScroll: true });
    }

    function setFieldValidationError(editor, field, message) {
        const wrapper = editor.querySelector(
            `[data-task-editor-field="${field.name}"]`
        );
        if (!wrapper) return;
        wrapper.classList.add("is-invalid");
        const control = wrapper.querySelector("input, textarea, select");
        const error = wrapper.querySelector("[data-field-error]");
        if (control) {
            control.setAttribute("aria-invalid", "true");
            if (error && error.id) {
                control.setAttribute("aria-errormessage", error.id);
            }
        }
        if (error) {
            error.textContent = message;
            error.hidden = false;
        }
    }

    function validateEditorForm(editor, task) {
        clearEditorValidation(editor);
        const form = editorForm(editor);
        if (!form) return false;
        const fields = formFieldsForTask(task || {
            taskType: editor.dataset.taskType || ""
        });
        const messages = [];
        fields.forEach(field => {
            if (!field.required) return;
            const control = form.elements[field.name];
            if (!control) return;
            if (!String(control.value || "").trim()) {
                const fallback = (
                    field.requiredMessage || `${field.label} is required.`
                );
                const message = field.requiredMessageKey
                    ? translateMessage(
                        field.requiredMessageKey,
                        { label: field.label },
                        fallback
                    )
                    : fallback;
                setFieldValidationError(editor, field, message);
                messages.push(message);
            }
        });
        if (!messages.length) return true;
        showValidationSummary(editor, messages);
        return false;
    }

    function setEditorSubmitting(editor, submitting) {
        const value = submitting ? "true" : "false";
        editor.dataset.submitting = value;
        const form = editorForm(editor);
        if (!form) return;
        form.dataset.submitting = value;
        form.setAttribute("aria-busy", submitting ? "true" : "false");
        const submitButton = form.querySelector(
            "[data-task-editor-submit]"
        );
        if (submitButton) {
            submitButton.disabled = (
                submitting ||
                editor.dataset.outcomeUncertain === "true" ||
                editor.dataset.prerequisiteState !== "ready"
            );
            submitButton.textContent = submitting ? "Saving…" : "Save changes";
            submitButton.setAttribute(
                "aria-busy",
                submitting ? "true" : "false"
            );
        }
    }

    function clearFieldError(control) {
        if (!control || !control.closest) return;
        const field = control.closest("[data-task-editor-field]");
        if (!field) return;
        field.classList.remove("is-invalid");
        const error = field.querySelector("[data-field-error]");
        if (error) {
            error.hidden = true;
            error.textContent = "";
        }
        control.removeAttribute("aria-invalid");
        control.removeAttribute("aria-errormessage");
        const form = control.form;
        if (form && !form.querySelector("[data-task-editor-field].is-invalid")) {
            const summary = form.querySelector(
                "[data-task-editor-validation]"
            );
            if (summary) {
                summary.hidden = true;
                summary.replaceChildren();
            }
        }
    }

    function focusFirstEditorField(editor) {
        const field = editor.querySelector(
            "[data-task-editor-statement]:not([disabled]), " +
            "input:not([disabled]), textarea:not([disabled]), " +
            "[data-task-editor-submit]:not([disabled])"
        );
        if (field && !field.disabled && !field.hidden) {
            field.focus({ preventScroll: true });
        }
    }

    function focusEditorOnOpen(editor, options = {}) {
        if (!editor || editor.hidden) return;
        if (
            !options.loading &&
            editor.dataset.prerequisiteState === "ready"
        ) {
            focusFirstEditorField(editor);
            return;
        }
        if (typeof editor.focus === "function") {
            editor.focus({ preventScroll: true });
        }
    }

    function focusEditorDuringSubmit(editor, form) {
        if (!global.document) return;
        const active = global.document.activeElement;
        const submitButton = form
            ? form.querySelector("[data-task-editor-submit]")
            : null;
        if (
            !active ||
            active === submitButton ||
            !editor.contains(active)
        ) {
            editor.focus({ preventScroll: true });
        }
    }

    function closeEditor(trigger, editor, options = {}) {
        const restoreScroll = options.restoreScroll !== false;
        let scrollTarget = null;
        if (editor) {
            editor.hidden = true;
            if (restoreScroll && editor.dataset.returnScroll !== undefined) {
                const target = Number(editor.dataset.returnScroll);
                if (Number.isFinite(target)) scrollTarget = target;
                delete editor.dataset.returnScroll;
            }
        }
        if (trigger) {
            trigger.setAttribute("aria-expanded", "false");
            trigger.focus({ preventScroll: true });
        } else if (editor) {
            const card = editor.closest("li, article, .task-detail-card");
            if (card) {
                if (!card.hasAttribute("tabindex")) {
                    card.setAttribute("tabindex", "-1");
                }
                card.focus({ preventScroll: true });
            }
        }
        if (scrollTarget !== null) {
            window.scrollTo({
                top: scrollTarget,
                left: 0,
                behavior: "instant"
            });
        }
    }

    function setPrerequisiteState(editor, state, required) {
        editor.dataset.prerequisiteState = state;
        editor.dataset.prerequisiteRequired = required ? "true" : "false";
        const loading = editor.querySelector("[data-task-editor-loading]");
        const error = editor.querySelector("[data-task-editor-error]");
        const prerequisite = editor.querySelector(
            "[data-task-editor-prerequisite]"
        );
        const form = editorForm(editor);
        if (loading) loading.hidden = state !== "loading";
        if (error) error.hidden = state !== "error";
        if (form) {
            form.hidden = state !== "ready";
            Array.from(form.querySelectorAll(
                "input, textarea, select, button"
            )).forEach(control => {
                control.disabled = state !== "ready";
            });
        }
        if (prerequisite) {
            prerequisite.hidden = !(state === "ready" && required);
        }
        setEditorSubmitting(editor, false);
        editor.setAttribute(
            "aria-busy",
            state === "loading" ? "true" : "false"
        );
    }

    function statementOptionLabel(statement, index) {
        const statementId = (
            statement && statement.id
                ? statement.id
                : `statement-${index + 1}`
        );
        const snak = statement && statement.mainsnak;
        const dataValue = snak && snak.datavalue
            ? snak.datavalue.value
            : null;
        let valueLabel = "";
        if (dataValue && typeof dataValue === "object" && dataValue.id) {
            valueLabel = dataValue.id;
        } else if (typeof dataValue === "string") {
            valueLabel = dataValue;
        }
        return valueLabel ? `${statementId} — ${valueLabel}` : statementId;
    }

    function populateStatementSelect(editor, task, entity) {
        const select = editor.querySelector("[data-task-editor-statement]");
        const prerequisite = editor.querySelector(
            "[data-task-editor-prerequisite]"
        );
        if (!select || !prerequisite) return;
        const propertyId = (
            getTaskTypeEditor(task.taskType) || {}
        ).entityPropertyId;
        const claims = (
            entity && entity.claims && typeof entity.claims === "object"
                ? entity.claims
                : {}
        );
        const statements = (
            propertyId && Array.isArray(claims[propertyId])
                ? claims[propertyId]
                : []
        );
        select.replaceChildren();
        if (!statements.length) {
            const option = document.createElement("option");
            option.value = "";
            option.textContent = "No statements available";
            select.appendChild(option);
            select.disabled = true;
        } else {
            statements.forEach((statement, index) => {
                const option = document.createElement("option");
                option.value = (
                    statement && statement.id
                        ? statement.id
                        : `statement-${index + 1}`
                );
                option.textContent = statementOptionLabel(statement, index);
                select.appendChild(option);
            });
            select.disabled = false;
        }
        prerequisite.hidden = false;
    }

    function loadEditorPrerequisite(editor, task, options = {}) {
        if (!editor || !task) return Promise.resolve(false);
        const registration = getTaskTypeEditor(task.taskType);
        if (!registration) {
            if (options.focusFirst !== false) {
                focusEditorOnOpen(editor, { loading: true });
            }
            return Promise.resolve(false);
        }
        clearEditorValidation(editor);
        const required = taskRequiresEntityData(task);
        setPrerequisiteState(editor, required ? "loading" : "ready", required);
        if (!required) {
            if (options.focusFirst !== false) focusFirstEditorField(editor);
            return Promise.resolve(true);
        }
        if (options.focusFirst !== false) {
            focusEditorOnOpen(editor, { loading: true });
        }

        const requestId = String(
            (Number(editor.dataset.entityRequestId) || 0) + 1
        );
        editor.dataset.entityRequestId = requestId;
        const loadingDetail = editor.querySelector(
            "[data-task-editor-loading-detail]"
        );
        if (loadingDetail) {
            loadingDetail.textContent = (
                `Loading current Wikidata statement data for ` +
                `${task.taskType} (${task.qid})…`
            );
        }
        const errorMessage = editor.querySelector(
            "[data-task-editor-error-message]"
        );
        if (errorMessage) errorMessage.textContent = "";

        return fetch(`/api/tasks/entities/${encodeURIComponent(task.qid)}`, {
            headers: { Accept: "application/json" }
        })
            .then(async response => {
                let payload = null;
                try {
                    payload = await response.json();
                } catch (error) {
                    payload = null;
                }
                if (!response.ok) {
                    const detail = (
                        payload && payload.error
                            ? payload.error
                            : `Request failed (${response.status}).`
                    );
                    throw new Error(detail);
                }
                if (!payload || typeof payload !== "object") {
                    throw new Error("Empty Wikidata response.");
                }
                return payload;
            })
            .then(payload => {
                if (
                    editor.hidden ||
                    editor.dataset.entityRequestId !== requestId
                ) {
                    return false;
                }
                const entity = (
                    payload.entity && typeof payload.entity === "object"
                        ? payload.entity
                        : payload
                );
                setPrerequisiteState(editor, "ready", true);
                populateStatementSelect(editor, task, entity);
                if (options.focusFirst !== false) {
                    focusFirstEditorField(editor);
                }
                if (options.onReady) options.onReady(editor, task);
                return true;
            })
            .catch(error => {
                if (
                    editor.hidden ||
                    editor.dataset.entityRequestId !== requestId
                ) {
                    return false;
                }
                const detail = (
                    error && error.message
                        ? error.message
                        : "Please try again."
                );
                if (errorMessage) {
                    errorMessage.textContent = (
                        `Could not load current Wikidata data for ` +
                        `${task.taskType} (${task.qid}). ${detail}`
                    );
                }
                setPrerequisiteState(editor, "error", true);
                const retry = editor.querySelector(
                    "[data-task-editor-retry]"
                );
                if (retry) retry.focus({ preventScroll: true });
                if (options.onError) options.onError(editor, task, error);
                return false;
            });
    }

    function readEditorValues(form) {
        const values = {};
        Array.from(form.elements).forEach(control => {
            if (!control || !control.name) return;
            if (
                control.type === "submit" ||
                control.type === "button" ||
                control.type === "reset"
            ) {
                return;
            }
            values[control.name] = (
                typeof control.value === "string"
                    ? control.value.trim()
                    : ""
            );
        });
        return values;
    }

    function ensureStatusRegion() {
        let status = document.querySelector("[data-task-editor-status]");
        if (!status) {
            status = document.createElement("div");
            status.className = "task-editor-status";
            status.setAttribute("data-task-editor-status", "");
            document.body.appendChild(status);
        }
        status.setAttribute("role", "status");
        status.setAttribute("aria-live", "polite");
        status.setAttribute("aria-atomic", "true");
        status.hidden = false;
        return status;
    }

    function showEditorStatus(message) {
        if (!message) return;
        const status = ensureStatusRegion();
        status.textContent = "";
        status.textContent = message;
    }

    function resolveSuccessMessage(registration, task, payload) {
        const message = registration.successMessage;
        if (typeof message === "function") {
            return String(message(task, payload) || "");
        }
        return String(message || "");
    }

    function autocompleteElements(input) {
        if (!input) return null;
        const field = input.closest("[data-task-editor-field]");
        const listboxId = input.getAttribute("aria-controls");
        const listbox = (
            listboxId && global.document
                ? global.document.getElementById(listboxId)
                : null
        ) || (
            field
                ? field.querySelector("[data-task-editor-suggestions]")
                : null
        );
        if (!listbox) return null;
        return { input, field, listbox };
    }

    function autocompleteOptions(listbox) {
        return Array.from(
            listbox.querySelectorAll('[role="option"]')
        );
    }

    function closeAutocomplete(input) {
        const parts = autocompleteElements(input);
        if (!parts) return;
        parts.listbox.hidden = true;
        input.setAttribute("aria-expanded", "false");
        input.removeAttribute("aria-activedescendant");
        autocompleteOptions(parts.listbox).forEach(option => {
            option.setAttribute("aria-selected", "false");
        });
    }

    function openAutocomplete(input, options, activeIndex = -1) {
        const parts = autocompleteElements(input);
        if (!parts) return [];
        if (!options.length) {
            closeAutocomplete(input);
            return [];
        }
        parts.listbox.hidden = false;
        input.setAttribute("aria-expanded", "true");
        options.forEach((option, index) => {
            option.setAttribute(
                "aria-selected",
                index === activeIndex ? "true" : "false"
            );
        });
        if (activeIndex >= 0 && options[activeIndex]) {
            input.setAttribute(
                "aria-activedescendant",
                options[activeIndex].id
            );
        } else {
            input.removeAttribute("aria-activedescendant");
        }
        return options;
    }

    function filterAutocomplete(input) {
        const parts = autocompleteElements(input);
        if (!parts) return [];
        const query = input.value.trim().toLowerCase();
        const all = autocompleteOptions(parts.listbox);
        all.forEach(option => {
            option.hidden = false;
            option.setAttribute("aria-selected", "false");
        });
        const matches = query
            ? all.filter(option => (
                (
                    option.getAttribute("data-suggestion-value") ||
                    option.textContent ||
                    ""
                ).toLowerCase().includes(query)
            ))
            : all;
        all.forEach(option => {
            if (!matches.includes(option)) option.hidden = true;
        });
        return matches;
    }

    function updateAutocomplete(input) {
        const matches = filterAutocomplete(input);
        if (!matches.length) {
            closeAutocomplete(input);
            return;
        }
        openAutocomplete(input, matches, -1);
    }

    function moveAutocompleteActive(input, direction) {
        const parts = autocompleteElements(input);
        if (!parts) return;
        if (parts.listbox.hidden) {
            const matches = filterAutocomplete(input);
            if (!matches.length) return;
            openAutocomplete(
                input,
                matches,
                direction > 0 ? 0 : matches.length - 1
            );
            return;
        }
        const matches = autocompleteOptions(parts.listbox).filter(
            option => !option.hidden
        );
        if (!matches.length) {
            closeAutocomplete(input);
            return;
        }
        const activeId = input.getAttribute("aria-activedescendant");
        const currentIndex = matches.findIndex(
            option => option.id === activeId
        );
        const nextIndex = direction > 0
            ? (currentIndex < 0 ? 0 : (currentIndex + 1) % matches.length)
            : (
                currentIndex < 0
                    ? matches.length - 1
                    : (currentIndex - 1 + matches.length) % matches.length
            );
        openAutocomplete(input, matches, nextIndex);
    }

    function selectAutocompleteOption(input, option) {
        if (!input || !option) return;
        const value = (
            option.getAttribute("data-suggestion-value") ||
            option.textContent ||
            ""
        );
        input.value = value;
        input.dispatchEvent(new Event("input", { bubbles: true }));
        input.dispatchEvent(new Event("change", { bubbles: true }));
        closeAutocomplete(input);
        input.focus({ preventScroll: true });
    }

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
            event.preventDefault();
            moveAutocompleteActive(
                input,
                event.key === "ArrowDown" ? 1 : -1
            );
            return;
        }
        if (event.key === "Enter") {
            if (!isOpen) return;
            const activeId = input.getAttribute("aria-activedescendant");
            let active = activeId
                ? global.document.getElementById(activeId)
                : null;
            if (!active) {
                active = autocompleteOptions(parts.listbox).find(
                    option => !option.hidden
                ) || null;
            }
            if (active) {
                event.preventDefault();
                selectAutocompleteOption(input, active);
            }
            return;
        }
        if (event.key === "Escape") {
            if (!isOpen) return;
            event.preventDefault();
            if (typeof event.stopImmediatePropagation === "function") {
                event.stopImmediatePropagation();
            } else {
                event.stopPropagation();
            }
            closeAutocomplete(input);
            return;
        }
        if (event.key === "Tab" && isOpen) {
            closeAutocomplete(input);
        }
    }

    function handleAutocompleteSuggestionClick(event) {
        const option = (
            event.target && event.target.closest
                ? event.target.closest(
                    "[data-task-editor-suggestions] [role='option']"
                )
                : null
        );
        if (!option) return;
        event.preventDefault();
        const listbox = option.closest("[data-task-editor-suggestions]");
        const field = listbox
            ? listbox.closest("[data-task-editor-field]")
            : null;
        const input = field
            ? field.querySelector("[data-task-editor-autocomplete]")
            : null;
        if (input) selectAutocompleteOption(input, option);
    }

    function handleAutocompleteMousedown(event) {
        const option = (
            event.target && event.target.closest
                ? event.target.closest(
                    "[data-task-editor-suggestions] [role='option']"
                )
                : null
        );
        if (option) event.preventDefault();
    }

    function handleAutocompleteFocusOut(event) {
        const input = (
            event.target && event.target.closest
                ? event.target.closest("[data-task-editor-autocomplete]")
                : null
        );
        if (!input) return;
        const related = event.relatedTarget;
        const field = input.closest("[data-task-editor-field]");
        if (related && field && field.contains(related)) return;
        closeAutocomplete(input);
    }

    function setOutcomeUncertain(editor, uncertain) {
        if (!editor) return;
        const value = uncertain ? "true" : "false";
        editor.dataset.outcomeUncertain = value;
        const form = editorForm(editor);
        if (form) form.dataset.outcomeUncertain = value;
        const submitButton = form
            ? form.querySelector("[data-task-editor-submit]")
            : null;
        if (submitButton) {
            submitButton.disabled = (
                Boolean(uncertain) ||
                editor.dataset.submitting === "true" ||
                editor.dataset.prerequisiteState !== "ready"
            );
        }
    }

    function finalizeConflictReload(editor, task) {
        if (!editor || !task) return;
        clearEditorValidation(editor);
        syncEditorFields(editor, task);
        setEditorSubmitting(editor, false);
        setOutcomeUncertain(editor, false);
        if (editor.dataset.prerequisiteState === "ready") {
            focusFirstEditorField(editor);
        } else {
            focusEditorOnOpen(editor);
        }
    }

    function reloadEditorAfterConflict(editor, task) {
        if (!editor || !task) return false;
        const handler = editor.scoutReloadHandler;
        if (typeof handler === "function") {
            let outcome;
            try {
                outcome = handler(editor, task);
            } catch (error) {
                outcome = false;
            }
            if (outcome && typeof outcome.then === "function") {
                return outcome.then(function (handled) {
                    if (handled === true) return true;
                    if (
                        global.document &&
                        global.document.body &&
                        global.document.body.contains(editor) &&
                        !editor.hidden
                    ) {
                        finalizeConflictReload(editor, task);
                    }
                    return false;
                }).catch(function () {
                    if (
                        global.document &&
                        global.document.body &&
                        global.document.body.contains(editor) &&
                        !editor.hidden
                    ) {
                        finalizeConflictReload(editor, task);
                    }
                    return false;
                });
            }
            if (outcome === true) return true;
        }
        finalizeConflictReload(editor, task);
        return true;
    }

    function recordEditorEvent(eventName, task) {
        const analytics = global.ScoutEditAnalytics;
        if (!analytics || typeof analytics.recordEvent !== "function") {
            return null;
        }
        const taskType = (
            task && typeof task === "object" ? task.taskType : task
        );
        return analytics.recordEvent(eventName, taskType);
    }

    function csrfToken() {
        if (global.document) {
            const meta = global.document.querySelector(
                'meta[name="csrf-token"]'
            );
            if (meta && typeof meta.content === "string" && meta.content) {
                return meta.content;
            }
            const body = global.document.body;
            if (body && body.dataset && body.dataset.inlineEditCsrf) {
                return body.dataset.inlineEditCsrf;
            }
        }
        return "";
    }

    function sendEditRequest(task, values) {
        if (!task || typeof global.fetch !== "function") {
            return Promise.resolve({ ok: true, status: 0, data: null });
        }
        const headers = { "Content-Type": "application/json" };
        const token = csrfToken();
        if (token) headers["X-CSRF-Token"] = token;
        const changes = {
            ...(values && typeof values === "object" ? values : {})
        };
        if (
            task.taskType === "missing_description" &&
            !Object.prototype.hasOwnProperty.call(changes, "language")
        ) {
            changes.language = (
                typeof task.language === "string" && task.language.trim()
                    ? task.language.trim()
                    : null
            );
        }
        const timeoutOverride = Number(
            global.SCOUT_EDIT_REQUEST_TIMEOUT_MS
        );
        const timeoutMs = (
            Number.isFinite(timeoutOverride) && timeoutOverride > 0
                ? timeoutOverride
                : 15000
        );
        let controller = null;
        if (typeof global.AbortController === "function") {
            controller = new global.AbortController();
        }
        let timeoutId = null;
        const timeoutPromise = new Promise(resolve => {
            timeoutId = setTimeout(function () {
                if (controller) {
                    try {
                        controller.abort();
                    } catch (error) {
                        // Ignore abort failures; the timeout outcome stands.
                    }
                }
                resolve({
                    ok: false,
                    status: 0,
                    timeout: true,
                    data: {
                        code: "network_timeout",
                        outcome: "unknown",
                        retryable: false
                    }
                });
            }, timeoutMs);
        });
        let request;
        try {
            request = global.fetch("/api/tasks/edits", {
                method: "POST",
                headers: headers,
                body: JSON.stringify({
                    qid: task.qid,
                    taskType: task.taskType,
                    expectedLabel: task.label || "",
                    changes: changes
                }),
                credentials: "same-origin",
                keepalive: true,
                signal: controller ? controller.signal : undefined
            });
        } catch (error) {
            if (timeoutId !== null) clearTimeout(timeoutId);
            return Promise.resolve({
                ok: false,
                status: 0,
                networkError: true,
                data: {
                    code: "network_error",
                    outcome: "unknown",
                    retryable: false
                }
            });
        }
        const fetchPromise = Promise.resolve(request).then(async response => {
            let data = null;
            if (response && typeof response.json === "function") {
                try {
                    data = await response.json();
                } catch (error) {
                    data = null;
                }
            }
            if (!response) {
                return {
                    ok: false,
                    status: 0,
                    data: data,
                    networkError: true
                };
            }
            return {
                ok: Boolean(response.ok),
                status: response.status,
                data: data
            };
        }).catch(error => ({
            ok: false,
            status: 0,
            data: null,
            networkError: true
        }));
        return Promise.race([fetchPromise, timeoutPromise]).then(result => {
            if (timeoutId !== null) {
                clearTimeout(timeoutId);
                timeoutId = null;
            }
            if (result && result.networkError) {
                return {
                    ok: false,
                    status: 0,
                    networkError: true,
                    data: {
                        code: "network_error",
                        outcome: "unknown",
                        retryable: false
                    }
                };
            }
            return result;
        });
    }

    function applyServerError(editor, task, status, payload) {
        clearEditorValidation(editor);
        const body = (
            payload &&
            typeof payload === "object" &&
            !Array.isArray(payload)
                ? payload
                : {}
        );
        const fieldErrors = (
            body.fieldErrors &&
            typeof body.fieldErrors === "object" &&
            !Array.isArray(body.fieldErrors)
                ? body.fieldErrors
                : {}
        );
        const fieldErrorCodes = (
            body.fieldErrorCodes &&
            typeof body.fieldErrorCodes === "object" &&
            !Array.isArray(body.fieldErrorCodes)
                ? body.fieldErrorCodes
                : {}
        );
        const fields = formFieldsForTask(task || {
            taskType: editor ? editor.dataset.taskType || "" : ""
        });
        const messages = [];
        const mappedFieldErrors = {};
        const fieldNames = Array.from(new Set([
            ...Object.keys(fieldErrorCodes),
            ...Object.keys(fieldErrors)
        ]));
        fieldNames.forEach(name => {
            const field = fields.find(item => item.name === name) || {
                name: name,
                label: name
            };
            const fieldLabel = field.label || name;
            const genericFieldFallback = translateMessage(
                "field_errors.fallback_labeled",
                { label: fieldLabel },
                "This value is not valid."
            );
            const translationKey = fieldErrorTranslationKey(
                fieldErrorCodes,
                fieldErrors,
                name
            );
            const message = translationKey
                ? translateMessage(
                    translationKey,
                    { label: fieldLabel },
                    genericFieldFallback
                )
                : genericFieldFallback;
            mappedFieldErrors[name] = message;
            const wrapper = Array.from(
                editor.querySelectorAll("[data-task-editor-field]")
            ).find(item => (
                item.getAttribute("data-task-editor-field") === name
            ));
            const control = wrapper
                ? wrapper.querySelector("input, textarea, select")
                : null;
            if (wrapper && control) {
                setFieldValidationError(editor, field, message);
            }
            messages.push(message);
        });
        const code = typeof body.code === "string" ? body.code.trim() : "";
        const bodyOutcome = (
            typeof body.outcome === "string" ? body.outcome.trim() : ""
        );
        const bodyRetryable = (
            typeof body.retryable === "boolean" ? body.retryable : null
        );
        const isConflict = (
            status === 409 ||
            code === "conflict" ||
            code === "already_resolved"
        );
        let outcomeUncertain = false;
        if (bodyOutcome === "unknown") {
            outcomeUncertain = true;
        } else if (bodyOutcome === "not_applied") {
            outcomeUncertain = false;
        } else if (!isConflict && !messages.length) {
            if (
                !status ||
                status >= 500 ||
                code === "network_timeout" ||
                code === "network_error" ||
                code === "upstream_timeout" ||
                code === "upstream_outcome_unknown"
            ) {
                outcomeUncertain = true;
            }
        }
        const translationKey = errorTranslationKey(
            code,
            status,
            bodyOutcome || (outcomeUncertain ? "unknown" : "")
        );
        const generalFallback = translateMessage(
            "errors.fallback",
            {},
            "Something went wrong. Please try again."
        );
        const generalMessage = translateMessage(
            translationKey,
            {},
            generalFallback
        );
        if (messages.length) {
            showValidationSummary(editor, messages);
            setOutcomeUncertain(editor, false);
        } else {
            const alertOptions = {};
            if (isConflict) {
                alertOptions.actionLabel = translateMessage(
                    "actions.reload",
                    {},
                    "Reload"
                );
                alertOptions.onAction = function () {
                    reloadEditorAfterConflict(editor, task);
                };
            }
            if (outcomeUncertain) {
                const verifyGuidance = translateMessage(
                    "guidance.verify_item",
                    {},
                    "Check the item on Wikidata before trying again."
                );
                const closeGuidance = translateMessage(
                    "guidance.close_reopen",
                    {},
                    "If the change is not there, close and reopen the editor."
                );
                const itemUrl = (
                    task &&
                    typeof task.wikidataUrl === "string" &&
                    task.wikidataUrl.trim()
                        ? task.wikidataUrl.trim()
                        : (
                            "https://www.wikidata.org/wiki/" +
                            encodeURIComponent(task && task.qid ? task.qid : "")
                        )
                );
                alertOptions.guidance = (
                    `${verifyGuidance} ${closeGuidance}`
                );
                alertOptions.linkLabel = translateMessage(
                    "actions.check_item",
                    {},
                    "Check item on Wikidata"
                );
                alertOptions.linkHref = itemUrl;
            }
            showEditorFormAlert(editor, generalMessage, alertOptions);
            setOutcomeUncertain(editor, outcomeUncertain);
        }
        if (code === "already_resolved") {
            recordEditorOutcome(task, "already_resolved");
        } else if (status === 409 || code === "conflict") {
            recordEditorOutcome(task, "conflict");
        } else {
            recordEditorOutcome(task, "failed");
        }
        return {
            code: code,
            fieldErrors: mappedFieldErrors,
            generalMessage: generalMessage,
            messages: messages,
            outcome: outcomeUncertain ? "unknown" : "not_applied",
            retryable: (
                !outcomeUncertain &&
                (bodyRetryable === null ? true : bodyRetryable)
            ),
            status: status
        };
    }

    const EDIT_OUTCOME_EVENTS = {
        succeeded: "editor_succeeded",
        success: "editor_succeeded",
        already_resolved: "editor_already_resolved",
        conflict: "editor_conflicted",
        conflicted: "editor_conflicted",
        failed: "editor_failed",
        failure: "editor_failed"
    };

    function recordEditorOutcome(task, outcome) {
        const eventName = EDIT_OUTCOME_EVENTS[outcome];
        if (!eventName) return null;
        return recordEditorEvent(eventName, task);
    }

    async function commitEditorForm(editor, task) {
        if (!editor || !task) return false;
        if (editor.dataset.outcomeUncertain === "true") return false;
        if (editor.dataset.submitting === "true") return false;
        if (editor.dataset.prerequisiteState !== "ready") return false;
        const registration = getTaskTypeEditor(task.taskType);
        if (!registration) return false;
        if (!validateEditorForm(editor, task)) return false;
        setEditorSubmitting(editor, true);
        const form = editorForm(editor);
        if (!form) {
            setEditorSubmitting(editor, false);
            return false;
        }
        recordEditorEvent("editor_submitted", task);
        let values;
        let payload;
        try {
            values = readEditorValues(form);
            payload = (
                registration.buildPayload(task, values) ||
                createTaskPayloadBuilder(task.taskType)(task, values)
            );
        } catch (error) {
            setEditorSubmitting(editor, false);
            recordEditorEvent("editor_failed", task);
            return false;
        }
        focusEditorDuringSubmit(editor, form);
        const response = await sendEditRequest(task, values);
        if (!response || !response.ok) {
            setEditorSubmitting(editor, false);
            applyServerError(
                editor,
                task,
                response ? response.status : 0,
                response ? response.data : null
            );
            return false;
        }
        try {
            if (payload && typeof payload === "object") {
                Object.assign(task, payload);
            }
            const message = resolveSuccessMessage(
                registration,
                task,
                payload
            );
            if (message) {
                editor.dataset.lastSuccessMessage = message;
                showEditorStatus(message);
            }
            recordEditorEvent("editor_succeeded", task);
            return true;
        } catch (error) {
            setEditorSubmitting(editor, false);
            recordEditorEvent("editor_failed", task);
            return false;
        }
    }

    function syncAccessibleLabels(editor, trigger, task) {
        const label = `Edit task: ${task.taskType} for ${task.label || task.qid}`;
        if (trigger) trigger.setAttribute("aria-label", label);
        if (editor) {
            editor.setAttribute("aria-label", label);
            const context = editor.querySelector('[id$="-context"]');
            if (context) {
                context.textContent = ` for ${task.label || task.qid}`;
            }
        }
    }

    function showDiscardConfirmation(trigger, editor, task, intent, close) {
        const returnFocus = (
            document.activeElement &&
            typeof document.activeElement.focus === "function"
                ? document.activeElement
                : null
        );
        pendingClose = {
            trigger,
            editor,
            task,
            intent,
            close,
            returnFocus
        };
        const overlay = ensureOverlay();
        overlay.hidden = false;
        const continueButton = overlay.querySelector(
            "[data-task-discard-continue]"
        );
        if (continueButton) continueButton.focus({ preventScroll: true });
    }

    function hideDiscardConfirmation() {
        const overlay = document.querySelector("[data-task-discard-overlay]");
        if (overlay) overlay.hidden = true;
    }

    function hasPendingDiscard() {
        return Boolean(pendingClose);
    }

    function continueEditing() {
        const pending = pendingClose;
        pendingClose = null;
        hideDiscardConfirmation();
        if (pending && pending.editor && !pending.editor.hidden) {
            const returnFocus = pending.returnFocus;
            const target = (
                returnFocus &&
                pending.editor.contains(returnFocus) &&
                !returnFocus.disabled &&
                typeof returnFocus.focus === "function"
                    ? returnFocus
                    : pending.editor.querySelector(
                        "input:not([disabled]), textarea:not([disabled]), " +
                        "select:not([disabled]), button:not([disabled])"
                    )
            );
            if (target) target.focus({ preventScroll: true });
        }
    }

    function confirmDiscard() {
        const pending = pendingClose;
        pendingClose = null;
        hideDiscardConfirmation();
        if (!pending) return;
        const intent = { ...(pending.intent || {}), discarded: true };
        if (typeof pending.close === "function") {
            pending.close(
                pending.trigger,
                pending.editor,
                pending.task,
                intent
            );
        }
    }

    function requestClose(trigger, editor, task, intent, close) {
        if (editor && isEditorDirty(editor, task)) {
            showDiscardConfirmation(trigger, editor, task, intent, close);
            return false;
        }
        if (typeof close === "function") {
            close(trigger, editor, task, intent || {});
        }
        return true;
    }

    function mountSingle(options) {
        const task = options.task;
        const trigger = options.trigger;
        const container = options.editorContainer;
        if (!task || !trigger || !container) return null;
        ensureOverlay();
        const editorIdValue = (
            options.editorId ||
            trigger.getAttribute("aria-controls") ||
            editorId(task)
        );
        trigger.setAttribute("aria-controls", editorIdValue);
        container.innerHTML = editorMarkup(task, { editorId: editorIdValue });
        const editor = document.getElementById(editorIdValue);
        let isOpen = false;

        function finishClose(closeOptions = {}) {
            const wasOpen = isOpen;
            closeEditor(trigger, editor);
            trigger.setAttribute("aria-expanded", "false");
            isOpen = false;
            if (wasOpen && closeOptions.source !== "saved") {
                recordEditorEvent("editor_cancelled", task);
            }
            if (options.onClose) options.onClose();
        }

        function requestEditorClose(intent) {
            requestClose(
                trigger,
                editor,
                task,
                intent,
                function (_trigger, _editor, _task, closeIntent) {
                    finishClose({
                        source: closeIntent && closeIntent.source
                    });
                }
            );
        }

        function openEditor() {
            syncEditorFields(editor, task);
            editor.dataset.returnScroll = String(window.scrollY);
            editor.hidden = false;
            trigger.setAttribute("aria-expanded", "true");
            isOpen = true;
            recordEditorEvent("editor_opened", task);
            loadEditorPrerequisite(editor, task);
            if (options.onOpen) options.onOpen(editor, task);
        }

        trigger.addEventListener("click", function (event) {
            event.preventDefault();
            if (isOpen) {
                requestEditorClose({ source: "toggle" });
            } else {
                openEditor();
            }
        });

        container.addEventListener("click", function (event) {
            const retry = event.target.closest("[data-task-editor-retry]");
            if (retry) {
                event.preventDefault();
                loadEditorPrerequisite(editor, task);
                return;
            }
            const cancel = event.target.closest("[data-task-editor-cancel]");
            if (cancel) {
                event.preventDefault();
                requestEditorClose({ source: "cancel" });
            }
        });

        container.addEventListener("input", function (event) {
            clearFieldError(event.target);
        });

        container.addEventListener("change", function (event) {
            clearFieldError(event.target);
        });

        container.addEventListener("submit", async function (event) {
            const form = event.target.closest("[data-task-editor-form]");
            if (!form) return;
            event.preventDefault();
            if (!(await commitEditorForm(editor, task))) return;
            syncAccessibleLabels(editor, trigger, task);
            if (options.onSave) options.onSave(task, editor);
            finishClose({ source: "saved" });
        });

        document.addEventListener("keydown", function (event) {
            if (event.key !== "Escape") return;
            if (hasPendingDiscard()) {
                event.preventDefault();
                continueEditing();
                return;
            }
            if (!isOpen || editor.hidden) return;
            event.preventDefault();
            requestEditorClose({ source: "escape" });
        });

        return {
            editor,
            trigger,
            task,
            open: openEditor,
            close: function () {
                if (isOpen) finishClose({ source: "external" });
            }
        };
    }

    registerDefaultTaskTypeEditors();

    global.ScoutTaskEditor = {
        escapeHtml,
        TASK_TYPE_EDITORS: TASK_TYPE_EDITOR_REGISTRY,
        taskTypeRegistry: TASK_TYPE_EDITOR_REGISTRY,
        getTaskTypeEditor,
        registerTaskTypeEditor,
        taskRequiresEntityData,
        editorId,
        triggerMarkup,
        editorMarkup,
        formProfileForTask,
        formFieldsForTask,
        renderFormScaffold,
        validateEditorForm,
        clearEditorValidation,
        clearFieldError,
        setEditorSubmitting,
        showEditorStatus,
        ensureOverlay,
        isEditorDirty,
        syncEditorFields,
        closeEditor,
        setPrerequisiteState,
        populateStatementSelect,
        loadEditorPrerequisite,
        readEditorValues,
        csrfToken,
        sendEditRequest,
        applyServerError,
        showEditorFormAlert,
        clearEditorFormAlert,
        reloadEditorAfterConflict,
        setOutcomeUncertain,
        closeAutocomplete,
        recordEditorEvent,
        recordEditorOutcome,
        commitEditorForm,
        syncAccessibleLabels,
        requestClose,
        hasPendingDiscard,
        continueEditing,
        mountSingle
    };

    function initializeEditorChrome() {
        ensureOverlay();
        ensureStatusRegion();
        document.addEventListener("input", handleAutocompleteInput);
        document.addEventListener("keydown", handleAutocompleteKeydown);
        document.addEventListener(
            "click",
            handleAutocompleteSuggestionClick
        );
        document.addEventListener(
            "mousedown",
            handleAutocompleteMousedown
        );
        document.addEventListener(
            "focusout",
            handleAutocompleteFocusOut
        );
    }

    if (document.body) {
        initializeEditorChrome();
    } else {
        document.addEventListener("DOMContentLoaded", initializeEditorChrome);
    }
})(window);
