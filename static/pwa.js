// Installable app: registers the service worker and drives the "Install app" menu item.
// IIFE so nothing leaks into the shared global scope.
(function () {
    const signedIn = document.currentScript?.dataset.signedIn === "1";

    // ── Service worker ─────────────────────────────────────────
    if ("serviceWorker" in navigator) {
        window.addEventListener("load", () => {
            navigator.serviceWorker.register("/sw.js", { scope: "/" }).then((reg) => {
                // Signed out (e.g. after logout on a shared phone): drop cached pages and list data
                if (!signedIn) (reg.active || navigator.serviceWorker.controller)?.postMessage("clear-user-data");
            }).catch(() => { /* not supported here (e.g. http on a LAN IP) — the site still works */ });
        });
    }

    // ── Install prompt ─────────────────────────────────────────
    const installBtn = document.getElementById("pwa-install-btn");
    if (!installBtn) return;   // only pages with the menu item take over the browser's install prompt

    const standalone = window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone === true;
    const isIOS = /iphone|ipad|ipod/i.test(navigator.userAgent)
        || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
    let deferredPrompt = null;

    const show = () => installBtn.classList.remove("hidden");
    const hide = () => installBtn.classList.add("hidden");

    if (!standalone) {
        window.addEventListener("beforeinstallprompt", (e) => {
            e.preventDefault();
            deferredPrompt = e;
            show();
        });
        if (isIOS) show();   // Safari has no prompt; we show how to do it instead
    }

    window.addEventListener("appinstalled", () => {
        deferredPrompt = null;
        hide();
        window.showSidebarToast?.(_t("Recipe Chef installed"));
    });

    function showIOSInstructions() {
        const sheet = document.createElement("div");
        sheet.className = "pwa-ios-sheet";
        sheet.setAttribute("role", "dialog");
        sheet.setAttribute("aria-label", _t("Install Recipe Chef"));
        sheet.innerHTML = `
            <div class="pwa-ios-backdrop"></div>
            <div class="pwa-ios-card">
                <p class="pwa-ios-title">${_t("Install Recipe Chef")}</p>
                <ol>
                    <li>${_t("Tap the <strong>Share</strong> button <span aria-hidden=\"true\">⬆︎</span> in Safari's toolbar")}</li>
                    <li>${_t("Choose <strong>Add to Home Screen</strong>")}</li>
                    <li>${_t("Tap <strong>Add</strong>")}</li>
                </ol>
                <button type="button" class="pwa-ios-close">${_t("Got it")}</button>
            </div>`;
        document.body.appendChild(sheet);
        sheet.addEventListener("click", (e) => {
            if (e.target.closest(".pwa-ios-close") || e.target.classList.contains("pwa-ios-backdrop")) sheet.remove();
        });
    }

    installBtn.addEventListener("click", async () => {
        if (deferredPrompt) {
            deferredPrompt.prompt();
            const { outcome } = await deferredPrompt.userChoice;
            deferredPrompt = null;
            if (outcome === "accepted") hide();
        } else if (isIOS) {
            showIOSInstructions();
        }
    });
})();
