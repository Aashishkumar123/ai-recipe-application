// Share popover for My Recipes: public link on/off, copy, open, and the phone's share sheet.
// window.ShareLink.open(anchorButton, { kind, title, isPublic, url, setPublic(bool) → {is_public, url} })
(function () {
    let pop = null;
    let anchor = null;

    function close() {
        pop?.remove();
        pop = null;
        anchor?.setAttribute("aria-expanded", "false");
        anchor = null;
        document.removeEventListener("keydown", onKey);
        document.removeEventListener("click", onOutside, true);
    }
    function onKey(e) { if (e.key === "Escape") { const a = anchor; close(); a?.focus(); } }
    function onOutside(e) { if (pop && !pop.contains(e.target) && !anchor?.contains(e.target)) close(); }

    function position() {
        if (!pop || !anchor) return;
        const r = anchor.getBoundingClientRect();
        const width = Math.min(320, window.innerWidth - 24);
        pop.style.width = `${width}px`;
        pop.style.left = `${Math.max(12, Math.min(r.right - width, window.innerWidth - width - 12))}px`;
        pop.style.top = `${r.bottom + 8}px`;
    }

    function open(btn, opts) {
        if (pop && anchor === btn) { close(); return; }
        close();
        anchor = btn;
        btn.setAttribute("aria-expanded", "true");
        const state = { isPublic: !!opts.isPublic, url: opts.url || "", busy: false };
        pop = document.createElement("div");
        pop.className = "share-pop";
        pop.setAttribute("role", "dialog");
        pop.setAttribute("aria-label", _t("Share {title}", { title: opts.title }));
        document.body.appendChild(pop);

        function render() {
            pop.innerHTML = `
                <div class="share-pop-row">
                    <div>
                        <p class="share-pop-title">${_t("Public link")}</p>
                        <p class="share-pop-sub"></p>
                    </div>
                    <button type="button" class="toggle-switch share-pop-toggle" role="switch" aria-checked="${state.isPublic}" aria-label="${_t("Public link")}"${state.busy ? " disabled" : ""}><span class="toggle-thumb"></span></button>
                </div>
                ${state.isPublic && state.url ? `
                <div class="share-pop-link">
                    <input type="text" readonly aria-label="${_t("Link")}">
                    <button type="button" class="share-pop-copy">${_t("Copy")}</button>
                </div>
                <div class="share-pop-actions">
                    <a class="share-pop-open" target="_blank" rel="noopener">${_t("Open page ↗")}</a>
                    ${navigator.share ? `<button type="button" class="share-pop-native">${_t("Share…")}</button>` : ""}
                </div>` : ""}`;
            pop.querySelector(".share-pop-sub").textContent = state.isPublic
                ? (opts.kind === "collection"
                    ? _t("Anyone with the link can see this collection, with a preview when it's posted. Your name and email aren't shown.")
                    : _t("Anyone with the link can see this recipe, with a preview when it's posted. Your name and email aren't shown."))
                : (opts.kind === "collection"
                    ? _t("Turn on to get a link you can send or post. Only you can see this collection until then.")
                    : _t("Turn on to get a link you can send or post. Only you can see this recipe until then."));
            const input = pop.querySelector(".share-pop-link input");
            if (input) input.value = state.url;
            pop.querySelector(".share-pop-open")?.setAttribute("href", state.url);
            position();
        }

        pop.addEventListener("click", async (e) => {
            if (e.target.closest(".share-pop-toggle") && !state.busy) {
                state.busy = true;
                const wanted = !state.isPublic;
                state.isPublic = wanted;   // optimistic
                render();
                try {
                    const result = await opts.setPublic(wanted);
                    state.isPublic = result.is_public;
                    state.url = result.url || state.url;
                    if (wanted) copy(true);
                } catch (err) {
                    state.isPublic = !wanted;
                    window.showSidebarToast?.(err.message);
                }
                state.busy = false;
                render();
                return;
            }
            if (e.target.closest(".share-pop-copy")) copy();
            if (e.target.closest(".share-pop-native")) {
                navigator.share({ title: opts.title, url: state.url }).catch(() => {});
            }
        });
        pop.addEventListener("focusin", (e) => { if (e.target.matches(".share-pop-link input")) e.target.select(); });

        async function copy(quiet = false) {
            try {
                await navigator.clipboard.writeText(state.url);
                window.showSidebarToast?.(quiet ? _t("Link is on — copied to clipboard") : _t("Link copied"));
            } catch {
                pop?.querySelector(".share-pop-link input")?.select();
            }
        }

        render();
        document.addEventListener("keydown", onKey);
        setTimeout(() => document.addEventListener("click", onOutside, true));
    }

    window.addEventListener("resize", position);
    window.addEventListener("scroll", position, true);
    window.ShareLink = { open, close };
})();
