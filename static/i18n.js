(function (global) {
    "use strict";

    const FALLBACK_MESSAGE = "Something went wrong. Please try again.";
    const DEFAULT_LOCALE = (
        typeof global.SCOUT_I18N_DEFAULT_LOCALE === "string" &&
        global.SCOUT_I18N_DEFAULT_LOCALE.trim()
    ) ? global.SCOUT_I18N_DEFAULT_LOCALE.trim() : "en";
    const catalogs = {};
    let activeLocale = null;

    function normalizeLocale(locale) {
        if (typeof locale !== "string") return "";
        return locale.trim().toLowerCase();
    }

    function registerCatalog(locale, messages) {
        const normalized = normalizeLocale(locale);
        if (!normalized || !messages || typeof messages !== "object") {
            return false;
        }
        const existing = catalogs[normalized] || {};
        Object.keys(messages).forEach(key => {
            if (typeof messages[key] === "string" && messages[key].trim()) {
                existing[key] = messages[key];
            }
        });
        catalogs[normalized] = existing;
        return true;
    }

    function defaultCatalogs() {
        const configured = global.SCOUT_I18N_CATALOGS;
        if (!configured || typeof configured !== "object") return;
        Object.keys(configured).forEach(locale => {
            registerCatalog(locale, configured[locale]);
        });
    }

    function currentLocale() {
        if (activeLocale) return activeLocale;
        if (global.document && global.document.documentElement) {
            const lang = global.document.documentElement.getAttribute("lang");
            if (lang && lang.trim()) return normalizeLocale(lang);
        }
        return normalizeLocale(DEFAULT_LOCALE) || "en";
    }

    function localeCandidates(locale) {
        const normalized = normalizeLocale(locale);
        const candidates = [];
        if (normalized) {
            candidates.push(normalized);
            const base = normalized.split("-", 1)[0];
            if (base && !candidates.includes(base)) candidates.push(base);
        }
        const fallbackLocale = normalizeLocale(DEFAULT_LOCALE) || "en";
        if (!candidates.includes(fallbackLocale)) {
            candidates.push(fallbackLocale);
        }
        return candidates;
    }

    function interpolate(template, params) {
        if (typeof template !== "string") return "";
        if (!params || typeof params !== "object") return template;
        return template.replace(/\{([A-Za-z0-9_]+)\}/g, function (match, name) {
            if (!Object.prototype.hasOwnProperty.call(params, name)) {
                return "";
            }
            const value = params[name];
            return value === null || value === undefined ? "" : String(value);
        });
    }

    function safeFallback(locale, params) {
        for (const candidate of localeCandidates(locale)) {
            const catalog = catalogs[candidate];
            const fallback = catalog && catalog["errors.fallback"];
            if (typeof fallback === "string" && fallback.trim()) {
                return interpolate(fallback, params);
            }
        }
        return interpolate(FALLBACK_MESSAGE, params);
    }

    function translate(key, params, fallback) {
        const locale = currentLocale();
        if (typeof key === "string" && key.trim()) {
            for (const candidate of localeCandidates(locale)) {
                const catalog = catalogs[candidate];
                const template = catalog && catalog[key];
                if (typeof template === "string" && template.trim()) {
                    return interpolate(template, params);
                }
            }
        }
        if (typeof fallback === "string" && fallback.trim()) {
            return interpolate(fallback, params);
        }
        return safeFallback(locale, params);
    }

    function hasTranslation(key, locale) {
        if (typeof key !== "string" || !key.trim()) return false;
        const target = locale ? normalizeLocale(locale) : activeLocale;
        const candidates = target
            ? [target]
            : [currentLocale()];
        return candidates.some(candidate => {
            const catalog = catalogs[candidate];
            return Boolean(
                catalog &&
                typeof catalog[key] === "string" &&
                catalog[key].trim()
            );
        });
    }

    function setLocale(locale) {
        const normalized = normalizeLocale(locale);
        activeLocale = normalized || null;
        return currentLocale();
    }

    function resetLocale() {
        activeLocale = null;
        return currentLocale();
    }

    function getLocale() {
        return currentLocale();
    }

    defaultCatalogs();

    global.ScoutI18n = {
        DEFAULT_LOCALE: DEFAULT_LOCALE,
        FALLBACK_MESSAGE: FALLBACK_MESSAGE,
        t: translate,
        translate: translate,
        registerCatalog: registerCatalog,
        hasTranslation: hasTranslation,
        setLocale: setLocale,
        resetLocale: resetLocale,
        getLocale: getLocale,
        interpolate: interpolate
    };
})(window);
