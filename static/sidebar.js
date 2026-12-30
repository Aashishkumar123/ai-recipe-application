// Shared UI: sidebar toggle, profile dropdown, sign-in modal
// Included in base.html so it runs on every page.

// --- Sidebar search ---
const sidebarSearch      = document.getElementById("sidebar-search");
const sidebarSearchClear = document.getElementById("sidebar-search-clear");

function filterSidebarChats(q) {
    const history = document.getElementById("sidebar-history");
    if (!history) return;

    history.classList.toggle("is-searching", !!q);   // a collapsed Pinned list still shows matches
    const allItems = history.querySelectorAll(".chat-item");
    let visibleCount = 0;

    allItems.forEach((item) => {
        const title = item.querySelector("a")?.textContent?.trim().toLowerCase() ?? "";
        const match = !q || title.includes(q);
        item.style.display = match ? "" : "none";
        if (match) visibleCount++;
    });

    // Show/hide section containers when all their items are filtered out
    Array.from(history.children).forEach((child) => {
        if (child.tagName !== "DIV") return;
        if (child.id === "sidebar-empty" || child.id === "sidebar-no-results") return;
        const items = child.querySelectorAll(".chat-item");
        if (!items.length) return;
        const anyVisible = Array.from(items).some((it) => it.style.display !== "none");
        child.style.display = anyVisible ? "" : "none";
    });

    // No-results message
    let noResults = document.getElementById("sidebar-no-results");
    if (!q) {
        noResults?.remove();
        return;
    }
    if (visibleCount === 0) {
        if (!noResults) {
            noResults = document.createElement("div");
            noResults.id = "sidebar-no-results";
            noResults.className = "flex flex-col items-center gap-1.5 py-6 px-4";
            history.appendChild(noResults);
        }
        noResults.innerHTML =
            `<span class="text-lg">🔍</span>` +
            `<p class="text-zinc-500 text-xs text-center leading-relaxed">${escapeHtml(_t("No conversations match"))}<br>` +
            `<span class="text-zinc-400 font-medium">"${q}"</span></p>`;
    } else {
        noResults?.remove();
    }
}

sidebarSearch?.addEventListener("input", () => {
    const q = sidebarSearch.value.trim().toLowerCase();
    sidebarSearchClear?.classList.toggle("hidden", !q);
    filterSidebarChats(q);
    window.SidebarChats?.search(q);
});

sidebarSearchClear?.addEventListener("click", () => {
    if (sidebarSearch) { sidebarSearch.value = ""; sidebarSearch.focus(); }
    sidebarSearchClear.classList.add("hidden");
    filterSidebarChats("");
    window.SidebarChats?.search("");
});

// Clear search when starting a new chat
document.getElementById("new-chat-btn")?.addEventListener("click", () => {
    if (sidebarSearch) { sidebarSearch.value = ""; sidebarSearchClear?.classList.add("hidden"); }
    filterSidebarChats("");
    window.SidebarChats?.search("");
});

// --- Older sidebar chats ---
// The sidebar starts with pinned chats + the newest page (context_processors.SIDEBAR_PAGE_SIZE).
// Reaching #sidebar-more loads the next page; a search also asks the server, so chats that
// aren't loaded yet still turn up (under "More results").
window.SidebarChats = (function () {
    const historyEl = document.getElementById("sidebar-history");
    const LABELS = { today: _t("Today"), yesterday: _t("Yesterday"), week: _t("Last 7 days"), older: _t("Older"), search: _t("More results") };
    let loading = null;
    let searchTimer = null;
    let searchSeq = 0;

    // The list for a date section, made (in date order, above "Show more") if it isn't there yet
    function listFor(key) {
        let list = document.getElementById(`sidebar-list-${key}`);
        if (list) return list;
        const section = document.createElement("div");
        section.id = `sidebar-section-${key}`;
        section.innerHTML = `<p class="text-zinc-600 text-[10px] font-semibold uppercase tracking-widest px-2 pb-1 pt-1.5">${LABELS[key]}</p>` +
            `<div id="sidebar-list-${key}" class="space-y-0.5"></div>`;
        const more = document.getElementById("sidebar-more");
        const search = document.getElementById("sidebar-section-search");
        historyEl.insertBefore(section, key === "search" ? more : (search || more));
        return section.lastElementChild;
    }

    function append(items, key) {
        let added = 0;
        items.forEach((it) => {
            if (document.querySelector(`.chat-menu-btn[data-chat-id="${it.id}"]`)) return;   // already listed
            const tpl = document.createElement("template");
            tpl.innerHTML = it.html.trim();
            listFor(key || it.bucket).appendChild(tpl.content);
            added++;
        });
        return added;
    }

    function currentQuery() {
        return sidebarSearch?.value.trim().toLowerCase() || "";
    }

    function loadMore() {
        const more = document.getElementById("sidebar-more");
        if (loading || !more) return loading || Promise.resolve();
        const btn = document.getElementById("sidebar-more-btn");
        if (btn) btn.textContent = _t("Loading…");
        loading = fetch(`/chat/api/sidebar-chats/?before=${encodeURIComponent(more.dataset.before)}`)
            .then((res) => { if (!res.ok) throw new Error(`HTTP ${res.status}`); return res.json(); })
            .then((data) => {
                // Rows already shown as search results move to their date section
                data.items.forEach((it) => document.querySelector(`#sidebar-section-search .chat-menu-btn[data-chat-id="${it.id}"]`)?.closest(".chat-item")?.remove());
                append(data.items);
                if (data.has_more && data.before) more.dataset.before = data.before;
                else { observer?.disconnect(); more.remove(); }
                if (currentQuery()) filterSidebarChats(currentQuery());
                if (btn) btn.textContent = _t("Show more chats");
            })
            .catch((err) => {
                console.error("sidebar chats", err);
                if (btn) btn.textContent = _t("Couldn't load more. Try again");
            })
            .finally(() => { loading = null; });
        return loading;
    }

    function search(q) {
        clearTimeout(searchTimer);
        const seq = ++searchSeq;
        document.getElementById("sidebar-section-search")?.remove();
        if (!q || !document.getElementById("sidebar-more")) return;   // everything is loaded: the page filter is enough
        searchTimer = setTimeout(async () => {
            try {
                const res = await fetch(`/chat/api/sidebar-chats/?q=${encodeURIComponent(q)}`);
                if (!res.ok || seq !== searchSeq) return;
                const data = await res.json();
                if (seq !== searchSeq) return;
                if (append(data.items, "search")) filterSidebarChats(currentQuery());
            } catch (err) { console.error("sidebar search", err); }
        }, 250);
    }

    const more = document.getElementById("sidebar-more");
    const observer = more && historyEl && "IntersectionObserver" in window
        ? new IntersectionObserver((entries) => {
            if (entries.some((e) => e.isIntersecting)) loadMore();
        }, { root: historyEl, rootMargin: "0px 0px 300px 0px" })
        : null;
    if (observer) observer.observe(more);
    document.getElementById("sidebar-more-btn")?.addEventListener("click", () => loadMore());

    return { loadMore, search };
})();

// --- Sidebar toggle (mobile) ---
const sidebar        = document.getElementById("sidebar");
const sidebarOverlay = document.getElementById("sidebar-overlay");
const sidebarToggle  = document.getElementById("sidebar-toggle");

function openSidebar() {
    sidebar?.classList.remove("-translate-x-full");
    sidebarOverlay?.classList.remove("hidden");
}

function closeSidebar() {
    sidebar?.classList.add("-translate-x-full");
    sidebarOverlay?.classList.add("hidden");
}

sidebarToggle?.addEventListener("click", () => {
    sidebar.classList.contains("-translate-x-full") ? openSidebar() : closeSidebar();
});

sidebarOverlay?.addEventListener("click", closeSidebar);

// --- Sidebar collapse (desktop) ---
const sidebarCollapseBtn = document.getElementById("sidebar-collapse-btn");
const collapseChevron    = document.getElementById("collapse-chevron");

function setSidebarCollapsed(collapsed) {
    if (!sidebar) return;
    sidebar.classList.toggle("is-collapsed", collapsed);
    if (collapseChevron) {
        // Sidebar-panel icon: arrow points out (expand) when collapsed, in (collapse) when expanded
        const arrow = collapsed ? '<path d="m14 9 3 3-3 3"/>' : '<path d="m16 15-3-3 3-3"/>';
        collapseChevron.innerHTML = '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M9 3v18"/>' + arrow;
    }
    if (sidebarCollapseBtn) {
        const label = collapsed ? _t("Expand sidebar") : _t("Collapse sidebar");
        sidebarCollapseBtn.setAttribute("aria-label", label);
        if (sidebarCollapseBtn.hasAttribute("data-tip")) sidebarCollapseBtn.dataset.tip = label;
        else sidebarCollapseBtn.title = label;
    }
    if (!collapsed) window.hideRailTip?.();
    localStorage.setItem("sidebarCollapsed", collapsed);
}

// Restore state on load (desktop only — don't collapse on mobile)
if (window.innerWidth >= 768) {
    setSidebarCollapsed(localStorage.getItem("sidebarCollapsed") === "true");
}

sidebarCollapseBtn?.addEventListener("click", () => {
    setSidebarCollapsed(!sidebar.classList.contains("is-collapsed"));
});

// Drag the sidebar's right edge (desktop): resize between MIN and MAX; narrower than COLLAPSE_AT
// snaps to the collapsed rail. However it's reopened (dragging the rail out, the button, double-click,
// Enter) it comes back at the width it had before collapsing; keep dragging to resize from there.
// Arrow keys resize. The width is kept in localStorage "sidebarWidth".
(function () {
    const handle = document.getElementById("sidebar-resizer");
    if (!sidebar || !handle) return;
    const MIN = 200, MAX = 420, COLLAPSE_AT = 150, STEP = 16;
    const clamp = (w) => Math.min(MAX, Math.max(MIN, Math.round(w)));
    const collapsed = () => sidebar.classList.contains("is-collapsed");
    const currentWidth = () => clamp(parseInt(sidebar.style.getPropertyValue("--sidebar-w"), 10) || 256);
    function setWidth(w, save) {
        sidebar.style.setProperty("--sidebar-w", clamp(w) + "px");
        if (save) { try { localStorage.setItem("sidebarWidth", String(clamp(w))); } catch { /* storage unavailable */ } }
    }
    // The width to come back to: the last one saved, else the original 256px
    function lastWidth() {
        let saved = NaN;
        try { saved = parseInt(localStorage.getItem("sidebarWidth"), 10); } catch { /* storage unavailable */ }
        return saved >= MIN && saved <= MAX ? saved : 256;
    }
    let startX = 0, startW = 0, moved = false, reopened = false;

    handle.addEventListener("pointerdown", (e) => {
        if (e.button !== 0 || window.innerWidth < 768) return;
        e.preventDefault();
        handle.setPointerCapture(e.pointerId);
        startX = e.clientX;
        startW = collapsed() ? sidebar.getBoundingClientRect().width : currentWidth();
        moved = false;
        reopened = false;
        sidebar.classList.add("is-resizing");
        document.body.classList.add("is-resizing-sidebar");
    });
    handle.addEventListener("pointermove", (e) => {
        if (!handle.hasPointerCapture(e.pointerId)) return;
        const dx = e.clientX - startX;
        if (Math.abs(dx) > 3) moved = true;
        if (!moved) return;
        const w = startW + dx;
        if (reopened) {
            // Just reopened at the previous width: it stays there until the pointer passes its edge
            const x = e.clientX - sidebar.getBoundingClientRect().left;
            if (x < COLLAPSE_AT) { reopened = false; setSidebarCollapsed(true); }
            else if (x > lastWidth()) { reopened = false; startX = e.clientX; startW = x; setWidth(x, false); }
            return;
        }
        if (w < COLLAPSE_AT) {
            if (!collapsed()) {
                setWidth(lastWidth(), false);   // undo the narrowing on the way down, so it reopens as it was
                setSidebarCollapsed(true);
            }
        } else if (collapsed()) {
            setWidth(lastWidth(), false);       // reopen at the previous width
            setSidebarCollapsed(false);
            reopened = true;
        } else {
            setWidth(w, false);
        }
    });
    function end(e) {
        if (!handle.hasPointerCapture(e.pointerId)) return;
        handle.releasePointerCapture(e.pointerId);
        sidebar.classList.remove("is-resizing");
        document.body.classList.remove("is-resizing-sidebar");
        if (moved && !collapsed() && !reopened) setWidth(currentWidth(), true);
        else if (collapsed()) setWidth(lastWidth(), false);
    }
    handle.addEventListener("pointerup", end);
    handle.addEventListener("pointercancel", end);
    handle.addEventListener("dblclick", () => setSidebarCollapsed(!collapsed()));
    handle.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setSidebarCollapsed(!collapsed()); return; }
        if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
        e.preventDefault();
        if (collapsed()) { if (e.key === "ArrowRight") { setWidth(lastWidth(), false); setSidebarCollapsed(false); } return; }
        const w = currentWidth() + (e.key === "ArrowRight" ? STEP : -STEP);
        if (w < MIN) setSidebarCollapsed(true); else setWidth(w, true);
    });
})();

// Tooltips for the collapsed rail: shown instantly to the right of the icon.
// Appended to <body> because #sidebar clips horizontal overflow.
(function () {
    if (!sidebar) return;
    let tip = null, current = null;
    const hide = () => { tip?.classList.remove("visible"); current = null; };
    window.hideRailTip = hide;
    function show(el) {
        // Move title → data-tip so the native tooltip doesn't double up.
        if (el.title) { el.dataset.tip = el.title; el.removeAttribute("title"); }
        const text = el.dataset.tip;
        if (!text) return;
        if (!tip) {
            tip = document.createElement("div");
            tip.className = "rail-tip";
            tip.setAttribute("role", "tooltip");
            document.body.appendChild(tip);
        }
        current = el;
        tip.textContent = text;
        const r = el.getBoundingClientRect();
        const left = Math.max(r.right, sidebar.getBoundingClientRect().right) + 8;
        tip.style.left = left + "px";
        tip.style.top = (r.top + r.height / 2) + "px";
        tip.classList.add("visible");
    }
    const target = (e) => sidebar.classList.contains("is-collapsed")
        ? e.target.closest?.("#sidebar [title], #sidebar [data-tip]") : null;
    sidebar.addEventListener("mouseover", (e) => { const el = target(e); if (el && el !== current) show(el); else if (!el) hide(); });
    sidebar.addEventListener("mouseleave", hide);
    sidebar.addEventListener("focusin", (e) => { const el = target(e); if (el && el.matches(":focus-visible")) show(el); });
    sidebar.addEventListener("focusout", hide);
    sidebar.addEventListener("click", hide);
    window.addEventListener("scroll", hide, true);
})();

// Wire collapsed new-chat icon to the real new-chat button
document.getElementById("new-chat-btn-icon")?.addEventListener("click", () => {
    document.getElementById("new-chat-btn")?.click();
});

// --- Profile dropdown ---
const profileBtn        = document.getElementById("profile-btn");
const profileDropdown   = document.getElementById("profile-dropdown");
const profileChevron    = document.getElementById("profile-chevron");
const languageToggleBtn = document.getElementById("language-toggle");
const languageSubmenu   = document.getElementById("language-submenu");
const languageArrow     = document.getElementById("language-arrow");
const fontToggleBtn     = document.getElementById("font-toggle");
const fontSubmenu       = document.getElementById("font-submenu");
const fontArrow         = document.getElementById("font-arrow");

function closeProfileDropdown() {
    profileDropdown?.classList.add("hidden");
    profileChevron?.classList.remove("rotate-180");
    languageSubmenu?.classList.add("hidden");
    languageArrow?.classList.remove("rotate-90");
    fontSubmenu?.classList.add("hidden");
    fontArrow?.classList.remove("rotate-90");
}

profileBtn?.addEventListener("click", (e) => {
    e.stopPropagation();
    const isOpen = !profileDropdown.classList.contains("hidden");
    if (isOpen) {
        closeProfileDropdown();
    } else {
        const rect = profileBtn.getBoundingClientRect();
        profileDropdown.style.left   = rect.left + "px";
        profileDropdown.style.bottom = (window.innerHeight - rect.top + 6) + "px";
        profileDropdown.style.width  = Math.max(220, rect.width) + "px";
        profileDropdown.classList.remove("hidden");
        profileChevron?.classList.add("rotate-180");
    }
});

profileDropdown?.addEventListener("click", (e) => e.stopPropagation());

document.addEventListener("click", closeProfileDropdown);
document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeProfileDropdown();
});

languageToggleBtn?.addEventListener("click", () => {
    languageSubmenu?.classList.toggle("hidden");
    languageArrow?.classList.toggle("rotate-90");
});

async function saveLanguage(lang) {
    try {
        const csrf = document.querySelector("[name=csrfmiddlewaretoken]")?.value;
        const res = await fetch("/auth/api/set-language/", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
            body: JSON.stringify({ language: lang }),
        });
        return res.ok;
    } catch (e) {
        console.error("Failed to save language:", e);
        return false;
    }
}

// The whole page is drawn in the chosen language, so switching reloads it. A message being typed is kept
// (chat.js puts it back), and a reply still being written finishes first.
function reloadInNewLanguage() {
    const input = document.getElementById("message-input");
    try { if (input?.value.trim()) sessionStorage.setItem("chatDraftBeforeSignin", input.value); } catch { /* storage off */ }
    const busy = () => document.querySelector("#send-btn.is-stop, .is-stop");
    if (!busy()) { location.reload(); return; }
    showSidebarToast(_t("The language changes when this reply finishes"));
    const wait = setInterval(() => { if (!busy()) { clearInterval(wait); location.reload(); } }, 500);
}

fontToggleBtn?.addEventListener("click", () => {
    fontSubmenu?.classList.toggle("hidden");
    fontArrow?.classList.toggle("rotate-90");
});

async function saveFont(font) {
    try {
        const csrf = document.querySelector("[name=csrfmiddlewaretoken]")?.value;
        await fetch("/auth/api/set-font/", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
            body: JSON.stringify({ font }),
        });
    } catch (e) {
        console.error("Failed to save font:", e);
    }
}

// --- Collapsible "Pinned" section (open/closed is remembered in this browser) ---
const PINNED_COLLAPSED_KEY = "sidebar-pinned-collapsed";

function pinnedCollapsed() {
    try { return localStorage.getItem(PINNED_COLLAPSED_KEY) === "1"; } catch { return false; }
}

function setPinnedCollapsed(collapsed) {
    const section = document.getElementById("sidebar-section-pinned");
    if (!section) return;
    section.classList.toggle("is-collapsed", collapsed);
    section.querySelector(".pinned-toggle")?.setAttribute("aria-expanded", String(!collapsed));
}

document.addEventListener("click", (e) => {
    if (!e.target.closest?.(".pinned-toggle")) return;
    const collapsed = !document.getElementById("sidebar-section-pinned")?.classList.contains("is-collapsed");
    setPinnedCollapsed(collapsed);
    try { localStorage.setItem(PINNED_COLLAPSED_KEY, collapsed ? "1" : "0"); } catch { /* private mode */ }
});
setPinnedCollapsed(pinnedCollapsed());

// --- Long chat titles scroll right to left on hover / focus ---
function startTitleScroll(link) {
    if (link.scrollWidth - link.clientWidth <= 1) return;   // fits: nothing to do
    let text = link.querySelector(".chat-title-text");
    if (!text) {
        text = document.createElement("span");
        text.className = "chat-title-text";
        text.textContent = link.textContent.trim();
        link.replaceChildren(text);
    }
    const dist = link.scrollWidth - link.clientWidth + 8;
    link.style.setProperty("--title-scroll", `-${dist}px`);
    link.style.setProperty("--title-scroll-time", `${Math.max(2, dist / 35).toFixed(1)}s`);
    link.classList.add("is-scrolling");
}

function stopTitleScroll(link) {
    link.classList.remove("is-scrolling");
}

["mouseover", "focusin"].forEach((type) => document.addEventListener(type, (e) => {
    const link = e.target.closest?.("#sidebar-history .chat-item > a");
    if (link && !link.classList.contains("is-scrolling")) startTitleScroll(link);
}));
["mouseout", "focusout"].forEach((type) => document.addEventListener(type, (e) => {
    const item = e.target.closest?.("#sidebar-history .chat-item");
    if (!item || item.contains(e.relatedTarget)) return;   // still inside the row
    const link = item.querySelector(":scope > a.is-scrolling");
    if (link) stopTitleScroll(link);
}));

// --- Chat item 3-dot menu ---
const chatMenuDropdown = document.getElementById("chat-menu-dropdown");
let menuChatId    = null;
let menuChatTitle = null;

function closeChatMenu() {
    chatMenuDropdown?.classList.add("hidden");
}

document.addEventListener("click", (e) => {
    const btn = e.target.closest(".chat-menu-btn");
    if (btn) {
        e.preventDefault();
        e.stopPropagation();
        menuChatId    = btn.dataset.chatId;
        menuChatTitle = btn.dataset.chatTitle;
        // Update pin label based on current pinned state
        const isPinned = btn.dataset.pinned === "true";
        const pinLabel = document.getElementById("chat-menu-pin-label");
        if (pinLabel) pinLabel.textContent = isPinned ? _t("Unpin") : _t("Pin");
        const lockLabel = document.getElementById("chat-menu-lock-label");
        if (lockLabel) lockLabel.textContent = btn.dataset.locked === "true" ? _t("Remove lock") : _t("Lock");
        const rect  = btn.getBoundingClientRect();
        chatMenuDropdown.classList.remove("hidden");   // measure the real height before placing it
        const dropW = chatMenuDropdown.offsetWidth || 176;
        const dropH = chatMenuDropdown.offsetHeight || 260;
        // Open to the right of the button so it never overlaps chat titles
        let left = rect.right + 4;
        let top  = rect.top;
        // Flip left if it would clip the right edge
        if (left + dropW > window.innerWidth - 4) left = rect.left - dropW - 4;
        // Clamp top so it doesn't go below viewport
        if (top + dropH > window.innerHeight - 8) top = window.innerHeight - dropH - 8;
        chatMenuDropdown.style.top  = Math.max(4, top)  + "px";
        chatMenuDropdown.style.left = Math.max(4, left) + "px";
        chatMenuDropdown.classList.remove("hidden");
    } else if (!e.target.closest("#chat-menu-dropdown")) {
        closeChatMenu();
    }
});

document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeChatMenu();
});

const pinSvg = `<svg class="shrink-0 ml-2.5 text-zinc-600" width="8" height="8" viewBox="0 0 24 24" fill="currentColor"><path d="M16 2v6l2 4v2h-6v6l-1 2-1-2v-6H4v-2l2-4V2h10z"/></svg>`;

function showSidebarToast(msg) {
    const toast = document.createElement("div");
    toast.className = "fixed bottom-4 left-1/2 -translate-x-1/2 z-[300] px-4 py-2 bg-zinc-800 border border-zinc-700 text-zinc-200 text-xs rounded-xl shadow-xl pointer-events-none";
    toast.textContent = msg;
    document.body.appendChild(toast);
    setTimeout(() => toast.remove(), 3000);
}

document.getElementById("chat-menu-pin")?.addEventListener("click", async () => {
    closeChatMenu();
    const menuBtn = document.querySelector(`.chat-menu-btn[data-chat-id="${menuChatId}"]`);
    if (!menuBtn) return;

    const wasPinned = menuBtn.dataset.pinned === "true";

    const res = await fetch("/chat/api/pin-chat/", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRFToken": getCSRF() },
        body: JSON.stringify({ chat_id: menuChatId }),
    }).catch(console.error);
    if (!res) return;

    if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        showSidebarToast(data.message || _t("Could not pin chat"));
        return;
    }

    const { pinned } = await res.json();
    menuBtn.dataset.pinned = pinned ? "true" : "false";

    const item = menuBtn.closest(".chat-item");
    if (!item) return;

    if (pinned) {
        // Ensure pinned section exists
        let pinnedSection = document.getElementById("sidebar-section-pinned");
        if (!pinnedSection) {
            pinnedSection = document.createElement("div");
            pinnedSection.id = "sidebar-section-pinned";
            pinnedSection.innerHTML =
                `<button type="button" class="pinned-toggle" aria-expanded="true" aria-controls="sidebar-list-pinned">` +
                `<svg width="9" height="9" viewBox="0 0 24 24" fill="currentColor"><path d="M16 2v6l2 4v2h-6v6l-1 2-1-2v-6H4v-2l2-4V2h10z"/></svg>${_t("Pinned")}` +
                `<svg class="pinned-chevron" width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg></button>` +
                `<div id="sidebar-list-pinned" class="space-y-0.5"></div>`;
            const history = document.getElementById("sidebar-history");
            history?.insertBefore(pinnedSection, history.firstChild);
            setPinnedCollapsed(pinnedCollapsed());
        }

        // Clone item, add pin indicator, move to pinned list
        const clone = item.cloneNode(true);
        // Add small pin icon before the link
        const link = clone.querySelector("a");
        if (link && !clone.querySelector(".pin-dot")) {
            const dot = document.createElement("span");
            dot.className = "pin-dot";
            dot.innerHTML = pinSvg;
            clone.insertBefore(dot, link);
        }
        clone.querySelector(".chat-menu-btn").dataset.pinned = "true";

        // Capture parent before removal
        const parentList = item.parentElement;
        document.getElementById("sidebar-list-pinned")?.prepend(clone);
        item.remove();

        // Remove the date section label if the list is now empty
        if (parentList && parentList.children.length === 0) {
            parentList.closest("div")?.remove();
        }
    } else {
        // Remove from pinned list, reload to restore correct date bucket
        item.remove();
        const pinnedList = document.getElementById("sidebar-list-pinned");
        if (pinnedList && pinnedList.children.length === 0) {
            document.getElementById("sidebar-section-pinned")?.remove();
        }
        window.location.reload();
    }
});

// Locked chats need the passcode (static/chat_lock.js) before they can be renamed or deleted
function unlockedFor(menuBtn) {
    if (menuBtn.dataset.locked !== "true" || !window.ChatLock) return Promise.resolve(true);
    return window.ChatLock.ensureUnlocked();
}

function menuButtonFor(chatId) {
    return document.querySelector(`.chat-menu-btn[data-chat-id="${chatId}"]`);
}

// Drop a chat row from the sidebar, and its date section if that was the last one
function removeSidebarItem(item) {
    const section = item.closest("[id^='sidebar-section-']");
    item.remove();
    if (section && !section.querySelector(".chat-item")) section.remove();
}

const lockIconSvg = `<svg class="chat-lock-icon shrink-0 text-zinc-600" width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-label="Locked"><rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>`;

function viewingChat(chatId) {
    return window.location.pathname.includes(chatId);
}

document.getElementById("chat-menu-archive")?.addEventListener("click", async () => {
    closeChatMenu();
    const chatId = menuChatId;
    const menuBtn = menuButtonFor(chatId);
    const res = await fetch("/chat/api/archive-chat/", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRFToken": getCSRF() },
        body: JSON.stringify({ chat_id: chatId, archived: true }),
    }).catch(console.error);
    if (!res?.ok) { showSidebarToast(_t("Could not archive the chat")); return; }
    if (viewingChat(chatId)) { window.location.href = "/chat/"; return; }
    const item = menuBtn?.closest(".chat-item");
    if (item) removeSidebarItem(item);
    showSidebarToast(_t("Chat archived. Find it in Settings → Privacy."));
});

document.getElementById("chat-menu-lock")?.addEventListener("click", async () => {
    closeChatMenu();
    const chatId = menuChatId;
    const menuBtn = menuButtonFor(chatId);
    if (!menuBtn || !window.ChatLock) return;
    const locking = menuBtn.dataset.locked !== "true";

    const body = { chat_id: chatId, locked: locking };
    if (locking && !window.ChatLock.hasPasscode) {
        const passcode = await window.ChatLock.choosePasscode();
        if (!passcode) return;
        body.passcode = passcode;
    }
    if (!locking && !(await window.ChatLock.ensureUnlocked())) return;

    const res = await fetch("/chat/api/lock-chat/", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRFToken": getCSRF() },
        body: JSON.stringify(body),
    }).catch(console.error);
    const data = res ? await res.json().catch(() => ({})) : {};
    if (!res?.ok) { showSidebarToast(data.error || _t("Could not change the lock")); return; }

    document.querySelectorAll(`.chat-menu-btn[data-chat-id="${chatId}"]`).forEach((btn) => {
        btn.dataset.locked = locking ? "true" : "false";
        if (locking) btn.dataset.public = "false";
        const item = btn.closest(".chat-item");
        item?.querySelector(".chat-lock-icon")?.remove();
        if (locking) btn.insertAdjacentHTML("beforebegin", lockIconSvg);
    });
    if (locking) {
        window.ChatLock.setHasPasscode(true);
        window.ChatLock.closeSession();
        if (viewingChat(chatId)) { window.location.reload(); return; }
        showSidebarToast(_t("Chat locked. You'll need your passcode to open it."));
    } else {
        showSidebarToast(_t("Lock removed"));
    }
});

document.getElementById("chat-menu-copy")?.addEventListener("click", async () => {
    closeChatMenu();
    const menuBtn = menuButtonFor(menuChatId);
    const isPublic = menuBtn?.dataset.public === "true";
    const url = `${window.location.origin}/chat/${isPublic ? "public/" : ""}${menuChatId}/`;
    try {
        await navigator.clipboard.writeText(url);
        showSidebarToast(isPublic ? _t("Link copied") : _t("Private link copied. Only you can open it."));
    } catch {
        showSidebarToast(_t("Could not copy the link"));
    }
});

document.getElementById("chat-menu-share")?.addEventListener("click", () => {
    closeChatMenu();
    const menuBtn = menuButtonFor(menuChatId);
    if (menuBtn?.dataset.locked === "true") {
        showSidebarToast(_t("Locked chats can't be shared. Remove the lock first."));
        return;
    }
    if (typeof window.openShareFor === "function") {
        window.openShareFor(menuChatId, menuBtn?.dataset.public === "true");
    } else {
        window.location.href = `/chat/${menuChatId}/#share`;   // the Share dialog lives on the chat page
    }
});

document.getElementById("chat-menu-rename")?.addEventListener("click", async () => {
    closeChatMenu();
    const menuBtn = document.querySelector(`.chat-menu-btn[data-chat-id="${menuChatId}"]`);
    if (!menuBtn) return;
    if (!(await unlockedFor(menuBtn))) return;
    const item = menuBtn.closest(".chat-item");
    const link = item?.querySelector("a");
    if (!link) return;

    const savedTitle = menuChatTitle;
    const input = document.createElement("input");
    input.type  = "text";
    input.value = savedTitle;
    input.className = "flex-1 min-w-0 px-3 py-1.5 text-xs bg-zinc-700 text-zinc-100 rounded-md outline-none border border-zinc-500 focus:border-brand-500";

    link.replaceWith(input);
    input.focus();
    input.select();

    async function commitRename() {
        const newTitle = input.value.trim() || savedTitle;
        const a = document.createElement("a");
        a.href      = `/chat/${menuChatId}/`;
        a.className = link.className;
        a.textContent = newTitle;
        input.replaceWith(a);
        menuBtn.dataset.chatTitle = newTitle;
        if (newTitle !== savedTitle) {
            await fetch("/chat/api/rename-chat/", {
                method: "POST",
                headers: { "Content-Type": "application/json", "X-CSRFToken": getCSRF() },
                body: JSON.stringify({ chat_id: menuChatId, title: newTitle }),
            }).catch(console.error);
            // Sync the header title if this is the currently open chat
            const headerDisplay = document.getElementById("chat-title-display");
            if (headerDisplay && headerDisplay.textContent.trim() === savedTitle) {
                headerDisplay.textContent = newTitle;
            }
        }
    }

    input.addEventListener("blur",    commitRename);
    input.addEventListener("keydown", (e) => {
        if (e.key === "Enter")  { e.preventDefault(); input.blur(); }
        if (e.key === "Escape") { input.value = savedTitle; input.blur(); }
    });
});

document.getElementById("chat-menu-delete")?.addEventListener("click", async () => {
    closeChatMenu();
    // Inline confirm banner instead of browser dialog
    const menuBtn = document.querySelector(`.chat-menu-btn[data-chat-id="${menuChatId}"]`);
    const item = menuBtn?.closest(".chat-item");
    if (!item) return;
    if (!(await unlockedFor(menuBtn))) return;

    // Replace item content with a mini confirm row
    const savedHTML = item.innerHTML;
    item.innerHTML =
        `<span class="flex-1 px-3 py-2 text-xs text-zinc-400 truncate">${_t("Delete this chat?")}</span>` +
        `<button id="confirm-delete-yes" class="shrink-0 px-2 py-1 mr-0.5 text-[11px] font-medium bg-red-600 hover:bg-red-500 text-white rounded-md transition-colors">${_t("Delete")}</button>` +
        `<button id="confirm-delete-no"  class="shrink-0 px-2 py-1 mr-1   text-[11px] text-zinc-400 hover:text-zinc-200 transition-colors">${_t("Cancel")}</button>`;

    const idToDelete = menuChatId;

    document.getElementById("confirm-delete-no").addEventListener("click", () => {
        item.innerHTML = savedHTML;
    });

    document.getElementById("confirm-delete-yes").addEventListener("click", async () => {
        item.style.opacity = "0.4";
        await fetch("/chat/api/delete-chat/", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRFToken": getCSRF() },
            body: JSON.stringify({ chat_id: idToDelete }),
        }).catch(console.error);
        item.remove();
        // Redirect if we're currently viewing the deleted chat
        if (window.location.pathname.includes(idToDelete)) {
            window.location.href = "/chat/";
        }
    });
});

document.querySelectorAll(".language-option").forEach((btn) => {
    btn.addEventListener("click", () => {
        const lang = btn.dataset.lang;
        document.querySelectorAll(".language-option .lang-check").forEach((c) => c.classList.add("hidden"));
        btn.querySelector(".lang-check")?.classList.remove("hidden");
        const label = document.getElementById("active-language-label");
        if (label) label.textContent = lang;
        closeProfileDropdown();
        const current = document.documentElement.dataset.language;
        if (current === lang) return;
        saveLanguage(lang).then((ok) => {
            if (ok) reloadInNewLanguage();
            else showSidebarToast(_t("Couldn't change the language. Try again."));
        });
    });
});

document.querySelectorAll(".font-option").forEach((btn) => {
    btn.addEventListener("click", () => {
        const font = btn.dataset.font;
        document.querySelectorAll(".font-option .font-check").forEach((c) => c.classList.add("hidden"));
        btn.querySelector(".font-check")?.classList.remove("hidden");
        const label = document.getElementById("active-font-label");
        if (label) label.textContent = font === "system" ? "System" : font.charAt(0).toUpperCase() + font.slice(1);
        document.documentElement.setAttribute("data-font", font);
        saveFont(font);
        closeProfileDropdown();
    });
});

document.getElementById("logout-btn")?.addEventListener("click", async () => {
    closeProfileDropdown();
    await fetch("/auth/logout/", {
        method: "POST",
        headers: { "X-CSRFToken": getCSRF() },
    });
    window.location.reload();
});

// --- Sign-in modal ---
const signinModal   = document.getElementById("signin-modal");
const signinBackdrop = document.getElementById("signin-backdrop");
const signinClose   = document.getElementById("signin-close");
const signinBtn     = document.getElementById("signin-btn");
const stepMain      = document.getElementById("modal-step-main");
const stepOtp       = document.getElementById("modal-step-otp");
const stepSuccess   = document.getElementById("modal-step-success");
const emailForm     = document.getElementById("email-form");
const emailInput    = document.getElementById("signin-email");
const emailError    = document.getElementById("email-error");
const otpEmailLabel = document.getElementById("otp-email-display");
const otpBack       = document.getElementById("otp-back");
const verifyBtn     = document.getElementById("verify-btn");
const resendBtn     = document.getElementById("resend-btn");
const resendTimer   = document.getElementById("resend-timer");
const otpInputs     = document.querySelectorAll(".otp-input");

let resendInterval = null;

// mode "signup" shows the create-account wording; anything else the sign-in wording (same form either way)
function openSigninModal(mode) {
    const signup = mode === "signup";
    for (const id of ["signin-title", "signin-subtitle"]) {
        const el = document.getElementById(id);
        if (el) el.textContent = signup ? el.dataset.signup : el.dataset.login;
    }
    signinModal?.classList.remove("hidden");
    document.body.classList.add("overflow-hidden");
    showMainStep();
    setTimeout(() => emailInput?.focus(), 50);
}

function closeSigninModal() {
    signinModal?.classList.add("hidden");
    document.body.classList.remove("overflow-hidden");
    clearInterval(resendInterval);
}

function showMainStep() {
    stepMain?.classList.remove("hidden");
    stepOtp?.classList.add("hidden");
    if (emailInput) emailInput.value = "";
    emailError?.classList.add("hidden");
}

function showOtpStep(email, wait = 60) {
    stepMain?.classList.add("hidden");
    stepOtp?.classList.remove("hidden");
    if (otpEmailLabel) otpEmailLabel.textContent = email;
    otpInputs.forEach((i) => (i.value = ""));
    otpInputs[0]?.focus();
    startResendTimer(wait);
}

function startResendTimer(wait = 60) {
    let seconds = Math.max(1, Math.round(wait));
    if (resendBtn) resendBtn.disabled = true;
    if (resendTimer) resendTimer.textContent = ` (${seconds}s)`;
    clearInterval(resendInterval);
    resendInterval = setInterval(() => {
        seconds -= 1;
        if (seconds <= 0) {
            clearInterval(resendInterval);
            if (resendBtn) resendBtn.disabled = false;
            if (resendTimer) resendTimer.textContent = "";
        } else {
            if (resendTimer) resendTimer.textContent = ` (${seconds}s)`;
        }
    }, 1000);
}

signinBtn?.addEventListener("click", openSigninModal);
signinClose?.addEventListener("click", closeSigninModal);
signinBackdrop?.addEventListener("click", closeSigninModal);
document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && signinModal && !signinModal.classList.contains("hidden")) closeSigninModal();
});

function getCSRF() {
    return document.querySelector("[name=csrfmiddlewaretoken]")?.value ?? "";
}

emailForm?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const email = emailInput.value.trim();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
        if (emailError) emailError.textContent = _t("Please enter a valid email address.");
        emailError?.classList.remove("hidden");
        emailInput?.classList.add("border-red-400");
        return;
    }
    emailError?.classList.add("hidden");
    emailInput?.classList.remove("border-red-400");

    const submitBtn = document.getElementById("email-submit-btn");
    if (submitBtn) { submitBtn.disabled = true; submitBtn.textContent = _t("Sending…"); }

    try {
        const res = await fetch("/auth/request-otp/", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRFToken": getCSRF() },
            body: JSON.stringify({ email }),
        });
        const data = await res.json();
        // A code already went to this address a moment ago: let them type it
        if (res.status === 429 && data.code_sent) { showOtpStep(email, data.retry_after); return; }
        if (!res.ok) {
            if (emailError) emailError.textContent = data.error || _t("Failed to send code.");
            emailError?.classList.remove("hidden");
            emailInput?.classList.add("border-red-400");
            return;
        }
        showOtpStep(email);
    } catch {
        if (emailError) emailError.textContent = _t("Network error. Please try again.");
        emailError?.classList.remove("hidden");
    } finally {
        if (submitBtn) { submitBtn.disabled = false; submitBtn.textContent = _t("Continue with Email"); }
    }
});

emailInput?.addEventListener("input", () => {
    emailError?.classList.add("hidden");
    emailInput.classList.remove("border-red-400");
});

otpBack?.addEventListener("click", () => { clearInterval(resendInterval); showMainStep(); });

resendBtn?.addEventListener("click", async () => {
    const email = otpEmailLabel?.textContent;
    if (!email) return;
    otpInputs.forEach((i) => (i.value = ""));
    otpInputs[0]?.focus();
    otpError?.classList.add("hidden");
    startResendTimer();
    try {
        const res = await fetch("/auth/request-otp/", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRFToken": getCSRF() },
            body: JSON.stringify({ email }),
        });
        if (res.ok) return;
        const data = await res.json().catch(() => ({}));
        if (data.retry_after) startResendTimer(data.retry_after);
        if (otpError) otpError.textContent = data.error || _t("Couldn't send a new code.");
        otpError?.classList.remove("hidden");
    } catch {
        if (otpError) otpError.textContent = _t("Network error. Please try again.");
        otpError?.classList.remove("hidden");
    }
});

const otpError = document.getElementById("otp-error");

verifyBtn?.addEventListener("click", async () => {
    const code = Array.from(otpInputs).map((i) => i.value).join("");
    if (code.length < 6) {
        otpInputs.forEach((i) => i.classList.add("border-red-400"));
        return;
    }
    otpError?.classList.add("hidden");
    const email = otpEmailLabel?.textContent;

    if (verifyBtn) { verifyBtn.disabled = true; verifyBtn.textContent = _t("Verifying…"); }

    try {
        const res = await fetch("/auth/verify-otp/", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRFToken": getCSRF() },
            body: JSON.stringify({ email, code }),
        });
        const data = await res.json();
        if (!res.ok) {
            if (otpError) otpError.textContent = data.error || _t("Invalid code.");
            otpError?.classList.remove("hidden");
            otpInputs.forEach((i) => i.classList.add("border-red-400"));
            return;
        }
        // Show success loader then reload
        stepMain?.classList.add("hidden");
        stepOtp?.classList.add("hidden");
        if (stepSuccess) { stepSuccess.classList.remove("hidden"); stepSuccess.style.display = "flex"; }
        setTimeout(() => window.location.reload(), 2000);
    } catch {
        if (otpError) otpError.textContent = _t("Network error. Please try again.");
        otpError?.classList.remove("hidden");
    } finally {
        if (verifyBtn) { verifyBtn.disabled = false; verifyBtn.textContent = _t("Verify Code"); }
    }
});

otpInputs.forEach((inp, idx) => {
    inp.addEventListener("input", (e) => {
        e.target.value = e.target.value.replace(/\D/g, "");
        e.target.classList.remove("border-red-400");
        if (e.target.value && idx < otpInputs.length - 1) otpInputs[idx + 1].focus();
    });
    inp.addEventListener("keydown", (e) => {
        if (e.key === "Backspace") {
            if (!inp.value && idx > 0) { otpInputs[idx - 1].value = ""; otpInputs[idx - 1].focus(); }
            inp.classList.remove("border-red-400");
        }
    });
    inp.addEventListener("paste", (e) => {
        e.preventDefault();
        const digits = e.clipboardData.getData("text").replace(/\D/g, "").slice(0, 6);
        digits.split("").forEach((d, i) => { if (otpInputs[idx + i]) otpInputs[idx + i].value = d; });
        otpInputs[Math.min(idx + digits.length, otpInputs.length - 1)]?.focus();
    });
});

// --- Notification dropdown ---
const notifBtn      = document.getElementById("notif-btn");
const notifDropdown = document.getElementById("notif-dropdown");
const notifBadge    = document.getElementById("notif-badge");
const notifList     = document.getElementById("notif-list");
const notifEmpty    = document.getElementById("notif-empty");
const notifMarkAll  = document.getElementById("notif-mark-all");

let notifOpen = false;

const NOTIF_ICONS = {
    welcome:            "🍳",
    shared_chat_viewed: "👁️",
    recipe_tip:         "💡",
    weekly_digest:      "📬",
    recipe_suggestions: "✨",
    expiring:           "⏰",
    announcement:       "📣",
    system:             "🔔",
};

function timeAgo(isoString) {
    const diff = Math.floor((Date.now() - new Date(isoString)) / 1000);
    // In the interface language ("5 min ago", "il y a 5 min", "5 分前"…)
    const rtf = new Intl.RelativeTimeFormat(window._lang || "en", { numeric: "auto", style: "short" });
    if (diff < 60)   return rtf.format(0, "second");
    if (diff < 3600) return rtf.format(-Math.floor(diff / 60), "minute");
    if (diff < 86400) return rtf.format(-Math.floor(diff / 3600), "hour");
    return rtf.format(-Math.floor(diff / 86400), "day");
}

// Placeholder rows the first time the dropdown opens, until the list arrives
function showNotifSkeleton() {
    if (!notifList || notifList.querySelector(".notif-item, .notif-skel")) return;
    notifEmpty?.classList.add("hidden");
    const row = (a, b) => `<div class="notif-skel" aria-hidden="true"><span class="skel skel-circle"></span>` +
        `<span class="notif-skel-lines"><span class="skel skel-line" style="width:${a}"></span>` +
        `<span class="skel skel-line" style="width:${b};height:.5rem"></span></span></div>`;
    notifList.insertAdjacentHTML("beforeend", row("72%", "48%") + row("60%", "38%") + row("80%", "52%"));
}

function renderNotifications(notifications) {
    if (!notifList) return;
    // Remove all items and placeholders (leave empty state element in place)
    notifList.querySelectorAll(".notif-item, .notif-skel").forEach((el) => el.remove());

    if (notifications.length === 0) {
        notifEmpty?.classList.remove("hidden");
        return;
    }
    notifEmpty?.classList.add("hidden");

    notifications.forEach((n) => {
        const el = document.createElement("div");
        el.className = "notif-item" + (n.is_read ? "" : " unread");
        el.dataset.id = n.id;
        el.innerHTML =
            `<div class="notif-icon">${NOTIF_ICONS[n.type] || "🔔"}</div>` +
            `<div class="flex-1 min-w-0">` +
            `  <div class="notif-item-title">${escapeHtml(n.title)}</div>` +
            (n.body ? `<div class="notif-item-body">${escapeHtml(n.body)}</div>` : "") +
            `  <div class="notif-item-time">${timeAgo(n.created_at)}</div>` +
            `</div>` +
            (!n.is_read ? `<div class="notif-dot mt-1 shrink-0"></div>` : "");
        el.addEventListener("click", () => markRead(n.id, el, n.link));
        notifList.appendChild(el);
    });
}

function escapeHtml(str) {
    return str.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function updateBadge(count) {
    if (!notifBadge) return;
    if (count > 0) {
        notifBadge.textContent = count > 9 ? "9+" : String(count);
        notifBadge.classList.remove("hidden");
        notifBadge.classList.add("flex");
    } else {
        notifBadge.classList.add("hidden");
        notifBadge.classList.remove("flex");
    }
}

async function fetchNotifications() {
    try {
        const res  = await fetch("/auth/api/notifications/");
        const data = await res.json();
        renderNotifications(data.notifications || []);
        updateBadge(data.unread_count || 0);
    } catch (e) {
        console.error("Failed to fetch notifications:", e);
        notifList?.querySelectorAll(".notif-skel").forEach((el) => el.remove());
        if (!notifList?.querySelector(".notif-item")) notifEmpty?.classList.remove("hidden");
    }
}

async function markRead(id, el, link) {
    if (el && el.classList.contains("unread")) {
        el.classList.remove("unread");
        el.querySelector(".notif-dot")?.remove();
        await fetch("/auth/api/notifications/mark-read/", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRFToken": getCSRF() },
            body: JSON.stringify({ id }),
        }).catch(console.error);
        const currentBadge = parseInt(notifBadge?.textContent || "0", 10);
        updateBadge(Math.max(0, currentBadge - 1));
    }
    if (link) window.location.href = link;
}

function openNotifDropdown() {
    if (!notifBtn || !notifDropdown) return;
    const rect = notifBtn.getBoundingClientRect();
    notifDropdown.style.top  = (rect.bottom + 6) + "px";
    notifDropdown.style.left = Math.max(8, rect.right - 320) + "px";
    notifDropdown.classList.remove("hidden");
    notifOpen = true;
    showNotifSkeleton();
    fetchNotifications();
}

function closeNotifDropdown() {
    notifDropdown?.classList.add("hidden");
    notifOpen = false;
}

notifBtn?.addEventListener("click", (e) => {
    e.stopPropagation();
    notifOpen ? closeNotifDropdown() : openNotifDropdown();
});

notifDropdown?.addEventListener("click", (e) => e.stopPropagation());

document.addEventListener("click", (e) => {
    if (notifOpen && !e.target.closest("#notif-dropdown") && !e.target.closest("#notif-btn")) {
        closeNotifDropdown();
    }
});

notifMarkAll?.addEventListener("click", async () => {
    await fetch("/auth/api/notifications/mark-all-read/", {
        method: "POST",
        headers: { "X-CSRFToken": getCSRF() },
    }).catch(console.error);
    notifList?.querySelectorAll(".notif-item.unread").forEach((el) => {
        el.classList.remove("unread");
        el.querySelector(".notif-dot")?.remove();
    });
    updateBadge(0);
});


// Header "Log in" / "Sign up for free" (signed-out visitors, chat page)
document.querySelectorAll("[data-signin]").forEach((btn) => {
    btn.addEventListener("click", () => openSigninModal(btn.dataset.signin));
});
