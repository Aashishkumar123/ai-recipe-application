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
