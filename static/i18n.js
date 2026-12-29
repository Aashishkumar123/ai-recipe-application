// Interface translations for scripts: _t("Save"), _t("{n} items", {n: 3}).
// The catalog for the chosen language loads just before this file (see base.html); English needs none.
(function () {
    const catalog = window.I18N_CATALOG || {};
    window._t = function (text, values) {
        let out = catalog[text] || text;
        if (values) out = out.replace(/\{(\w+)\}/g, (m, k) => (k in values ? String(values[k]) : m));
        return out;
    };
    // The page's language, for dates and numbers: toLocaleDateString(_lang)
    window._lang = document.documentElement.lang || "en";
})();
// _tn(n, "{n} item", "{n} items", {extra}) — singular/plural, then translate
window._tn = function (n, singular, plural, values) {
    return window._t(Number(n) === 1 ? singular : plural, Object.assign({ n }, values || {}));
};

// Country names in the interface language, from ISO codes (no translation file needed):
// <span data-region="IT">Italy</span> → "Italia" / "इटली" / "イタリア"; data-region-title does the same for title.
(function () {
    let names = null;
    try { names = new Intl.DisplayNames([window._lang], { type: "region" }); } catch { /* old browser: keep the text */ }
    // "Italy 🇮🇹" → "IT"
    window._regionFromFlag = function (text) {
        const letters = [...String(text || "")].filter((c) => c.codePointAt(0) >= 0x1F1E6 && c.codePointAt(0) <= 0x1F1FF)
            .map((c) => String.fromCharCode(c.codePointAt(0) - 0x1F1E6 + 65));
        return letters.length >= 2 ? letters.slice(0, 2).join("") : "";
    };
    const nameOf = (code) => { try { return names?.of(code) || ""; } catch { return ""; } };
    window._localizeRegions = function (root) {
        if (!names || window._lang === "en") return;
        (root || document).querySelectorAll("[data-region]").forEach((el) => {
            const name = nameOf(el.dataset.region);
            if (!name) return;
            // keep a flag emoji that's part of the text ("Italy 🇮🇹" → "Italia 🇮🇹")
            const flag = [...el.textContent].filter((c) => c.codePointAt(0) >= 0x1F1E6 && c.codePointAt(0) <= 0x1F1FF).join("");
            el.textContent = flag ? `${name} ${flag}` : name;
        });
        (root || document).querySelectorAll("[data-region-title]").forEach((el) => {
            const name = nameOf(el.dataset.regionTitle);
            if (name) el.title = name;
        });
    };
    document.addEventListener("DOMContentLoaded", () => window._localizeRegions(document));
})();
