/*
 * Reusable reference editor for Scout's inline editing system.
 *
 * Provides source URL, optional title and optional retrieval date fields that
 * any task-type form can embed through ScoutTaskEditor field definitions,
 * plus validation and a consistent reference payload.
 */
(function (global) {
    "use strict";

    const DEFAULT_PREFIX = "reference";
    const DATE_PATTERN = /^(\d{4})-(\d{2})-(\d{2})$/;

    function fieldNames(prefix = DEFAULT_PREFIX) {
        return {
            url: `${prefix}Url`,
            title: `${prefix}Title`,
            retrieved: `${prefix}Retrieved`
        };
    }

    function validateSourceUrl(value) {
        const text = String(value ?? "").trim();
        if (!text) return "Source URL is required.";
        let parsed;
        try {
            parsed = new URL(text);
        } catch (error) {
            return "Enter a valid source URL starting with http:// or https://.";
        }
        if (
            (parsed.protocol !== "http:" && parsed.protocol !== "https:") ||
            !parsed.hostname
        ) {
            return "Enter a valid source URL starting with http:// or https://.";
        }
        return null;
    }

    function validateRetrievalDate(value) {
        const text = String(value ?? "").trim();
        if (!text) return null;
        const match = DATE_PATTERN.exec(text);
        if (!match) return "Enter the retrieval date as YYYY-MM-DD.";
        const year = Number(match[1]);
        const month = Number(match[2]);
        const day = Number(match[3]);
        const date = new Date(Date.UTC(year, month - 1, day));
        if (
            date.getUTCFullYear() !== year ||
            date.getUTCMonth() !== month - 1 ||
            date.getUTCDate() !== day
        ) {
            return "Enter a real calendar date for the retrieval date.";
        }
        return null;
    }

    function referenceFields(options = {}) {
        const names = fieldNames(options.prefix);
        return [
            {
                name: names.url,
                label: "Source URL",
                type: "url",
                required: true,
                help: "Link to the source that supports this statement.",
                validate: validateSourceUrl
            },
            {
                name: names.title,
                label: "Source title",
                type: "text",
                required: false,
                help: "Optional title of the source."
            },
            {
                name: names.retrieved,
                label: "Retrieved on",
                type: "date",
                required: false,
                help: "Optional date the source was accessed.",
                validate: validateRetrievalDate
            }
        ];
    }

    function validateReference(values, options = {}) {
        const names = fieldNames(options.prefix);
        const source = values || {};
        const errors = {};
        const urlError = validateSourceUrl(source[names.url]);
        if (urlError) errors[names.url] = urlError;
        const dateError = validateRetrievalDate(source[names.retrieved]);
        if (dateError) errors[names.retrieved] = dateError;
        return { valid: Object.keys(errors).length === 0, errors };
    }

    function buildReferencePayload(values, options = {}) {
        const names = fieldNames(options.prefix);
        const source = values || {};
        const { valid, errors } = validateReference(source, options);
        if (!valid) {
            const error = new Error("Invalid reference.");
            error.errors = errors;
            throw error;
        }
        const text = key => String(source[key] ?? "").trim();
        const payload = {
            url: text(names.url),
            title: text(names.title) || null,
            retrieved: text(names.retrieved) || null
        };
        if (Array.isArray(options.statementIds)) {
            payload.statementIds = options.statementIds
                .map(id => String(id ?? "").trim())
                .filter(Boolean);
        }
        return payload;
    }

    global.ScoutReferenceEditor = {
        fieldNames,
        referenceFields,
        validateSourceUrl,
        validateRetrievalDate,
        validateReference,
        buildReferencePayload
    };
})(window);
