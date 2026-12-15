// Shared helpers for showing Wikidata item labels in the interface language.
// Loaded in <head> so the page scripts below can use window.ScoutLabels.
window.ScoutLabels = (() => {
    const script = document.currentScript;
    const fallbackTitle = (script && script.dataset.fallbackTitle) || "";
    const gapTitle = (script && script.dataset.gapTitle) || "$1";

    function escapeAttr(value) {
        return String(value ?? "").replace(/[&<>"']/g, ch => ({
            "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
        }[ch]));
    }

    // Labels are requested in the interface language; the API validates it
    // and falls back (mul -> English -> QID) when no label exists.
    function language() {
        return document.documentElement.lang || "en";
    }

    function withLanguage(path) {
        const url = new URL(path, window.location.origin);
        url.searchParams.set("lang", language());
        return url.pathname + url.search;
    }

    // Attributes for the element showing a label: its real language, so
    // screen readers pronounce it correctly, and dir="auto" for RTL scripts.
    function titleAttributes(task) {
        const code = task.labelLanguage;
        const lang = code && code !== "mul" ? ` lang="${escapeAttr(code)}"` : "";
        return `${lang} dir="auto"`;
    }

    // A small code badge (e.g. "EN") when the label had to fall back to
    // another language. "mul" labels are language-neutral, so no badge.
    function fallbackBadge(task) {
        const code = task.labelLanguage;
        if (!code || code === "mul" || code === language()) return "";
        return ` <span class="label-fallback" lang="${escapeAttr(language())}"`
            + ` title="${escapeAttr(fallbackTitle)}">${escapeAttr(code.toUpperCase())}</span>`;
    }

    function languageName(code) {
        try {
            const names = new Intl.DisplayNames([language(), "en"], { type: "language" });
            const name = names.of(code);
            if (name && name.toLowerCase() !== code.toLowerCase()) return name;
        } catch (error) {}
        return code.toUpperCase();
    }

    function gapLanguage(task) {
        const code = task.gapLanguage;
        if (!code) return "";
        const name = languageName(code);
        return ` <span class="gap-language" lang="${escapeAttr(language())}"`
            + ` title="${escapeAttr(gapTitle.replace("$1", name))}">· ${escapeAttr(name)}</span>`;
    }

    function wikidataUrl(task) {
        const code = task.gapLanguage;
        if (code && /^Q[0-9]+$/.test(task.qid || "")) {
            return `https://www.wikidata.org/wiki/${task.qid}?uselang=${encodeURIComponent(code)}`;
        }
        return task.wikidataUrl;
    }

    return {
        language, withLanguage, titleAttributes, fallbackBadge,
        languageName, gapLanguage, wikidataUrl,
    };
})();
