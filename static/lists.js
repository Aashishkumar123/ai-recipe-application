// Shopping lists — sidebar "Lists" tab and the "Add to shopping list" picker on recipes.
// Wrapped in an IIFE so nothing collides with sidebar.js / page scripts; the public API is window.ShoppingLists.
(function () {
    const API = "/lists/api/";
    const panel = document.getElementById("sidebar-lists");
    if (!panel) return;

    const EXPANDED_KEY = "shoppingListsExpanded";
    const TAB_KEY = "sidebarTab";

    let lists = [];
    let loaded = false;
    let loading = null;
    let expanded = new Set(readJSON(EXPANDED_KEY, []));
    let editing = null;          // {type: "item"|"list", id}
    let openMenuId = null;
    let confirmDeleteId = null;
    let creating = false;
    let aisles = [];             // [{key, label, emoji}] in store order, from the API
    let movingItemId = null;     // item whose "move to aisle" chips are showing
    const sortRequested = new Set();   // lists already sent for AI aisle sorting this session
    let household = null;        // {id, name, version, paused, members: [{name, initial, me}]} when in one
    let householdKnown = false;  // a lists or pantry response has told us either way
    const flashIds = new Set();  // items someone else just added: highlighted once
    // Long lists draw only the first rows; "Show more" (or scrolling to it) draws the rest
    const LIST_CARDS = 15;       // list cards in the Lists tab
    const TICKED_SHOWN = 20;     // ticked items per open list
    const PANTRY_ROWS = 60;      // pantry items
    let listsShowAll = false;
    const tickedShowAll = new Set();   // list ids

    // ── Utilities ──────────────────────────────────────────────
    function readJSON(key, fallback) {
        try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; }
    }
    function saveExpanded() {
        try { localStorage.setItem(EXPANDED_KEY, JSON.stringify([...expanded])); } catch { /* storage unavailable */ }
    }
    function esc(str) {
        return String(str ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
    }
    function csrf() {
        return document.querySelector("[name=csrfmiddlewaretoken]")?.value
            || document.cookie.match(/csrftoken=([^;]+)/)?.[1] || "";
    }
    function toast(msg) {
        if (typeof window.showSidebarToast === "function") window.showSidebarToast(msg);
    }
    let inflight = 0;            // POSTs on their way; live sync waits so it can't undo an optimistic change
    async function api(path, body) {
        if (body !== undefined) inflight++;
        try { return await apiRequest(path, body); } finally { if (body !== undefined) inflight--; }
    }
    async function apiRequest(path, body) {
        let res;
        try {
            res = await fetch(API + path, body === undefined ? {} : {
                method: "POST",
                headers: { "Content-Type": "application/json", "X-CSRFToken": csrf() },
                body: JSON.stringify(body),
            });
        } catch {
            throw Object.assign(new Error(_t("You're offline — this needs a connection.")), { network: true });
        }
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw Object.assign(new Error(data.error || _t("Something went wrong.")), { status: res.status });
        return data;
    }

    // ── Offline queue ──────────────────────────────────────────
    // Changes made offline are saved in localStorage, applied to the in-memory lists right away,
    // re-applied after loading cached data (the service worker serves the last copy), and sent
    // to the server in order once the connection is back.
    const QUEUE_KEY = "shoppingOfflineQueue";
    const QUEUEABLE = [
        /^items\/\d+\/(update|delete)\/$/,
        /^\d+\/(items|clear-checked|update|rename|delete)\/$/,
        /^pantry\/(add|clear|\d+\/(delete|expiry|update))\/$/,
    ];
    let queue = readJSON(QUEUE_KEY, []);
    let flushing = false;

    const canQueue = (path) => QUEUEABLE.some((re) => re.test(path));
    const isOffline = () => navigator.onLine === false;
    function saveQueue() {
        try { localStorage.setItem(QUEUE_KEY, JSON.stringify(queue)); } catch { /* storage unavailable */ }
    }
    let tempCounter = 0;
    const nextTempId = () => -(Date.now() * 100 + (tempCounter++ % 100));   // negative = not on the server yet

    function findItem(id) {
        for (const list of lists) {
            const item = list.items.find((i) => i.id === id);
            if (item) return { list, item };
        }
        return {};
    }

    // Apply one queued change to the in-memory data. Idempotent, so replaying after a reload is safe.
    function applyLocal({ path, body = {}, tempIds = [] }) {
        let m;
        if ((m = path.match(/^items\/(\d+)\/update\/$/))) {
            const { item } = findItem(Number(m[1]));
            if (item) Object.assign(item, body);
        } else if ((m = path.match(/^items\/(\d+)\/delete\/$/))) {
            const { list } = findItem(Number(m[1]));
            if (list) list.items = list.items.filter((i) => i.id !== Number(m[1]));
        } else if ((m = path.match(/^(\d+)\/items\/$/))) {
            const list = findList(Number(m[1]));
            (body.items || []).forEach((text, i) => {
                if (list && !list.items.some((it) => it.id === tempIds[i])) {
                    list.items.push({ id: tempIds[i], text, checked: false, aisle: "", pending: true });
                }
            });
        } else if ((m = path.match(/^(\d+)\/clear-checked\/$/))) {
            const list = findList(Number(m[1]));
            if (list) list.items = list.items.filter((i) => !i.checked);
        } else if ((m = path.match(/^(\d+)\/(update|rename)\/$/))) {
            const list = findList(Number(m[1]));
            if (list) Object.assign(list, body);
        } else if ((m = path.match(/^(\d+)\/delete\/$/))) {
            lists = lists.filter((l) => l.id !== Number(m[1]));
        } else if (path === "pantry/add/") {
            (body.items || []).forEach((name, i) => {
                const exists = pantry.items.some((p) => p.id === tempIds[i] || p.name.toLowerCase() === name.toLowerCase());
                if (!exists) pantry.items.push({ id: tempIds[i], name, aisle: "", pending: true });
            });
        } else if ((m = path.match(/^pantry\/(\d+)\/delete\/$/))) {
            pantry.items = pantry.items.filter((p) => p.id !== Number(m[1]));
        } else if ((m = path.match(/^pantry\/(\d+)\/update\/$/))) {
            const item = pantry.items.find((p) => p.id === Number(m[1]));
            if (item && "quantity" in body) item.quantity = body.quantity;
        } else if ((m = path.match(/^pantry\/(\d+)\/expiry\/$/))) {
            const item = pantry.items.find((p) => p.id === Number(m[1]));
            if (item) Object.assign(item, { expires_on: body.expires_on || null, expiry_estimated: false });
        } else if (path === "pantry/clear/") {
            pantry.items = [];
        }
    }

    function queueChange(path, body) {
        const op = { path, body, tempIds: (body?.items || []).map(() => nextTempId()) };
        queue.push(op);
        saveQueue();
        applyLocal(op);
        return { queued: true };
    }

    async function flushQueue() {
        if (flushing || !queue.length || isOffline()) return;
        flushing = true;
        let sent = 0;
        try {
            while (queue.length) {
                try {
                    await api(queue[0].path, queue[0].body);
                } catch (err) {
                    // Still offline or the server is struggling: keep the rest for later.
                    // Rejected (e.g. the item was deleted on another device): drop it.
                    if (err.network || err.status >= 500) break;
                }
                queue.shift();
                saveQueue();
                sent++;
            }
        } finally {
            flushing = false;
        }
        if (sent) {
            await Promise.allSettled([load(true), loadPantry(true)]);
            toast(_tn(sent, "Synced {n} offline change", "Synced {n} offline changes"));
        }
        rerenderAll();
    }

    function offlineBanner() {
        if (!isOffline() && !queue.length) return "";
        const waiting = " · " + (queue.length ? _tn(queue.length, "{n} change will sync", "{n} changes will sync") : _t("showing your last synced lists"));
        return `<div class="sl-offline">${isOffline() ? "📴 " + esc(_t("Offline")) : "🔄 " + esc(_t("Syncing"))}${esc(waiting)}</div>`;
    }

    function rerenderAll() {
        if (loaded && !panel.classList.contains("hidden")) render();
        if (pantry.loaded && !pantryPanel?.classList.contains("hidden")) renderPantry();
    }

    window.addEventListener("online", () => { rerenderAll(); flushQueue(); });
    window.addEventListener("offline", rerenderAll);
    function upsert(list) {
        const i = lists.findIndex((l) => l.id === list.id);
        if (i === -1) lists.unshift(list); else lists[i] = list;
        lists.sort((a, b) => b.updated_at.localeCompare(a.updated_at));
    }
    function findList(id) { return lists.find((l) => l.id === id); }

    // ── Household (shared lists & pantry) ──────────────────────
    let renderPending = false, pantryRenderPending = false;
    function myName() { return household?.members.find((m) => m.me)?.name || ""; }

    function setHousehold(next) {
        if (next === undefined) return;
        household = next || null;
        householdKnown = true;
        scheduleSync();
    }

    function householdStrip({ invite = false } = {}) {
        if (!household) {
            return invite && householdKnown && lists.length
                ? `<a href="/household/" class="sl-household sl-household-invite">🏠 <span class="sl-household-name">${esc(_t("Share lists with your household"))}</span></a>` : "";
        }
        const faces = household.members.slice(0, 4).map((m, i) => `<span class="sl-face seat-c${i % 6}" title="${esc(m.name)}">${esc(m.initial)}</span>`).join("");
        const title = esc(household.paused ? _t("Sharing is paused — open the household page for details") : _t("Live: changes show up for everyone in a few seconds"));
        return `<a href="/household/" class="sl-household${household.paused ? " is-paused" : ""}" title="${title}">
            <span class="sl-live" aria-hidden="true"></span>
            <span class="sl-household-name">${esc(household.name)}${household.paused ? " · " + esc(_t("paused")) : ""}</span>
            <span class="sl-household-faces">${faces}</span>
        </a>`;
    }

    // Is the person in the middle of something a re-render would interrupt?
    const busyWithLists = () => editing !== null || creating || openMenuId !== null || movingItemId !== null;
    const busyWithPantry = () => pantry.editingQtyId !== null || pantry.editingExpiryId !== null || pantry.confirmClear;

    // Live updates: poll the household's version (cheap) every few seconds while the page is visible,
    // and reload the lists / pantry when it changes. Long-lived connections would tie up server threads.
    const SYNC_MS = 4000;
    let syncTimer = null, syncing = false;
    function scheduleSync(delay = SYNC_MS) {
        clearTimeout(syncTimer);
        syncTimer = null;
        if (!household || document.hidden) return;
        syncTimer = setTimeout(syncNow, delay);
    }

    async function syncNow() {
        if (syncing) return;
        if (isOffline() || queue.length || flushing || inflight || loading || pantry.loading) { scheduleSync(); return; }
        syncing = true;
        try {
            const data = await api("sync/");
            const next = data.household;
            const changed = !next || next.id !== household?.id || next.version !== household.version;
            household = next;
            if (changed) await refreshShared();
        } catch { /* offline or a blip: try again next time */ }
        finally {
            syncing = false;
            scheduleSync();
        }
    }

    async function refreshShared() {
        const listsVisible = !panel.classList.contains("hidden");
        const pantryVisible = pantryPanel && !pantryPanel.classList.contains("hidden");
        if (loaded) {
            if (listsVisible) {
                await load(true);
                if (inflight) return;            // something changed under us; the next poll catches up
                if (busyWithLists()) renderPending = true; else render();
            } else loaded = false;
        }
        if (pantry.loaded) {
            if (pantryVisible) {
                await loadPantry(true);
                if (busyWithPantry()) pantryRenderPending = true; else renderPantry();
            } else pantry.loaded = false;
        }
    }

    document.addEventListener("visibilitychange", () => { if (!document.hidden) scheduleSync(0); else scheduleSync(); });

    // Last copy of the Lists / Pantry tabs for this browser tab, shown right away after a refresh
    // while the fresh copy loads (instead of a skeleton). Keyed by account so a shared tab never mixes them.
    const SNAPSHOT_KEY = `sidebar-snapshot:${panel.dataset.owner || ""}:`;
    function saveSnapshot(kind, data) {
        try { sessionStorage.setItem(SNAPSHOT_KEY + kind, JSON.stringify(data)); } catch { /* storage full or unavailable */ }
    }
    function readSnapshot(kind) {
        try { return JSON.parse(sessionStorage.getItem(SNAPSHOT_KEY + kind)); } catch { return null; }
    }

    async function load(force = false) {
        if (loaded && !force) return lists;
        if (!loading) {
            loading = api("").then((data) => {
                const before = new Set(lists.flatMap((l) => l.items.map((i) => i.id)));
                lists = data.lists;
                aisles = data.aisles || [];
                saveSnapshot("lists", { lists: data.lists, aisles: aisles, household: data.household });
                if (loaded) lists.forEach((l) => l.items.forEach((i) => { if (!before.has(i.id)) flashIds.add(i.id); }));
                loaded = true;
                setHousehold(data.household);
                queue.forEach(applyLocal);   // changes made offline aren't on the server copy yet
                return lists;
            }).finally(() => { loading = null; });
        }
        return loading;
    }

    // ── Tabs ───────────────────────────────────────────────────
    const pantryPanel = document.getElementById("sidebar-pantry");
    const history = document.getElementById("sidebar-history");
    const searchWrap = document.getElementById("sidebar-search-wrap");

    // Placeholder rows while the Lists / Pantry tab loads (CSS: "Skeleton loaders")
    function skeleton(kind) {
        const line = (w) => `<span class="skel skel-line" style="width:${w}"></span>`;
        if (kind === "lists") {
            const card = (w, n) => `<div class="sl-skel-card"><span class="skel sl-skel-box"></span>${line(w)}<span class="skel sl-skel-pill" style="width:${n}"></span></div>`;
            return `<div class="sl-skel" role="status" aria-label="${esc(_t("Loading lists"))}"><span class="skel sl-skel-btn"></span>` +
                card("55%", "1.4rem") + card("42%", "1.6rem") + card("62%", "1.3rem") + `</div>`;
        }
        const row = (w, pill) => `<div class="sl-skel-row"><span class="skel sl-skel-box" style="border-radius:999px"></span>${line(w)}${pill ? '<span class="skel sl-skel-pill"></span>' : ""}</div>`;
        return `<div class="sl-skel" role="status" aria-label="${esc(_t("Loading pantry"))}"><span class="skel sl-skel-btn"></span>` +
            row("48%", true) + row("62%", false) + row("38%", true) + row("55%", true) + row("44%", false) + `</div>`;
    }

    function showTab(tab) {
        document.querySelectorAll("[data-sidebar-tab]").forEach((btn) => {
            const active = btn.dataset.sidebarTab === tab;
            btn.classList.toggle("active", active);
            btn.setAttribute("aria-selected", active);
        });
        // Collapsed rail: light up the open tab's icon, unless this page has its own (My Recipes, Settings)
        const pageIcon = document.querySelector(".rail-btn.is-active:not([data-rail-tab])");
        document.querySelectorAll(".rail-btn[data-rail-tab]").forEach((btn) => {
            const active = !pageIcon && btn.dataset.railTab === tab;
            btn.classList.toggle("is-active", active);
            btn.setAttribute("aria-pressed", String(active));
        });
        const isLists = tab === "lists";
        const isPantry = tab === "pantry";
        panel.classList.toggle("hidden", !isLists);
        pantryPanel?.classList.toggle("hidden", !isPantry);
        history?.classList.toggle("hidden", isLists || isPantry);
        searchWrap?.classList.toggle("hidden", isLists || isPantry);
        try { localStorage.setItem(TAB_KEY, tab); } catch { /* storage unavailable */ }
        if (isPantry) {
            const snap = !pantry.loaded && readSnapshot("pantry");
            if (snap) {
                pantry.items = snap.items || [];
                if (snap.aisles?.length) aisles = snap.aisles;
                setHousehold(snap.household);
                queue.forEach(applyLocal);
                renderPantry();
            } else if (!pantry.loaded) pantryPanel.innerHTML = skeleton("pantry");
            loadPantry().then(renderPantry).catch(() => {
                pantryPanel.innerHTML = `<p class="sl-muted px-2 py-6 text-center">${esc(_t("Couldn't load your pantry."))}</p>`;
            });
        }
        if (isLists) {
            const snap = !loaded && readSnapshot("lists");
            if (snap) {
                lists = snap.lists || [];
                aisles = snap.aisles || [];
                setHousehold(snap.household);
                queue.forEach(applyLocal);
                render();
            } else if (!loaded) panel.innerHTML = skeleton("lists");
            load().then(render).catch(() => {
                panel.innerHTML = `<p class="sl-muted px-2 py-6 text-center">${esc(_t("Couldn't load lists."))}</p>`;
            });
        }
    }

    document.querySelectorAll("[data-sidebar-tab]").forEach((btn) => {
        btn.addEventListener("click", () => showTab(btn.dataset.sidebarTab));
    });

    document.getElementById("lists-btn-icon")?.addEventListener("click", () => {
        if (typeof window.setSidebarCollapsed === "function") window.setSidebarCollapsed(false);
        showTab("lists");
    });
    document.getElementById("chats-btn-icon")?.addEventListener("click", () => {
        if (typeof window.setSidebarCollapsed === "function") window.setSidebarCollapsed(false);
        showTab("chats");
    });
    document.getElementById("pantry-btn-icon")?.addEventListener("click", () => {
        if (typeof window.setSidebarCollapsed === "function") window.setSidebarCollapsed(false);
        showTab("pantry");
    });

    function openListsTab(listId) {
        if (typeof window.setSidebarCollapsed === "function" && window.innerWidth >= 768) window.setSidebarCollapsed(false);
        if (typeof window.openSidebar === "function" && window.innerWidth < 768) window.openSidebar();
        if (listId) { expanded.add(listId); saveExpanded(); }   // open lists are always drawn
        showTab("lists");
    }

    // ── Rendering ──────────────────────────────────────────────
    const ICONS = {
        plus:    '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5v14M5 12h14"/></svg>',
        chevron: '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="m9 18 6-6-6-6"/></svg>',
        dots:    '<svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor"><circle cx="12" cy="5" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="12" cy="19" r="1.5"/></svg>',
        check:   '<svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"/></svg>',
        x:       '<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18M6 6l12 12"/></svg>',
        people:  '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.25" stroke-linecap="round" stroke-linejoin="round"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>',
        move:    '<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="m16 3 4 4-4 4"/><path d="M20 7H4"/><path d="m8 21-4-4 4-4"/><path d="M4 17h16"/></svg>',
    };

    function renderItem(item, { canMove = false } = {}) {
        const isEditing = editing?.type === "item" && editing.id === item.id;
        const moving = canMove && movingItemId === item.id;
        const by = item.by && item.by !== myName() ? `<span class="sl-by" title="${esc(_t("Added by {name}", { name: item.by }))}">${esc(item.by.slice(0, 1).toUpperCase())}</span>` : "";
        return `<li class="sl-item${item.checked ? " is-checked" : ""}${item.pending ? " is-pending" : ""}${flashIds.has(item.id) ? " is-flash" : ""}" data-item-id="${item.id}">
            <button type="button" class="sl-check" role="checkbox" aria-checked="${item.checked}" aria-label="${esc(_t("Mark {item} as bought", { item: item.text }))}"${item.pending ? " disabled" : ""}>${ICONS.check}</button>
            ${isEditing
                ? `<input class="sl-input sl-item-edit" value="${esc(item.text)}" maxlength="300">`
                : `<span class="sl-text" title="${esc(_t("Click to edit"))}">${esc(item.text)}</span>`}
            ${by}
            ${canMove ? `<button type="button" class="sl-icon-btn sl-item-move${moving ? " is-active" : ""}" aria-label="${esc(_t("Move to another aisle"))}" aria-expanded="${moving}">${ICONS.move}</button>` : ""}
            <button type="button" class="sl-icon-btn sl-item-delete" aria-label="${esc(_t("Delete item"))}">${ICONS.x}</button>
        </li>
        ${moving ? `<li class="sl-move-row" data-item-id="${item.id}">${aisles.map((a) =>
            `<button type="button" class="sl-aisle-chip${a.key === item.aisle ? " is-current" : ""}" data-aisle="${a.key}" title="${esc(a.label)}">${a.emoji}<span>${esc(a.label)}</span></button>`
        ).join("")}</li>` : ""}`;
    }

    // Aisle view: unchecked items grouped in store order, ticked items in an "In cart" section
    function renderGrouped(list) {
        // Items without an aisle are waiting for the AI (a failed sort moves them to "other" locally)
        const pending = list.items.filter((i) => !i.checked && !i.aisle);
        const groups = aisles.map((a) => ({
            ...a,
            items: list.items.filter((i) => !i.checked && i.aisle === a.key),
        })).filter((g) => g.items.length);
        const inCart = list.items.filter((i) => i.checked);
        const section = (title, items, extraClass = "") => `<li class="sl-group-title${extraClass}">${title}</li>${items.map((i) => renderItem(i, { canMove: true })).join("")}`;
        return `<ul class="sl-items is-grouped">
            ${groups.map((g) => section(`<span>${g.emoji}</span>${esc(g.label)}`, g.items)).join("")}
            ${pending.length ? section(`<span class="sl-spinner"></span>${esc(_t("Sorting into aisles…"))}`, pending, " is-pending") : ""}
            ${inCart.length ? section(`<span>✓</span>${esc(_t("In cart"))}`, inCart, " is-done") : ""}
        </ul>`;
    }

    function renderList(list) {
        const done = list.items.filter((i) => i.checked).length;
        const isOpen = expanded.has(list.id);
        // A long run of ticked items is cut short; the items still to buy are always all there
        let hiddenTicked = 0;
        let shown = list;
        if (isOpen && done > TICKED_SHOWN && !tickedShowAll.has(list.id)) {
            let ticked = 0;
            shown = { ...list, items: list.items.filter((i) => !i.checked || ++ticked <= TICKED_SHOWN || editing?.id === i.id) };
            hiddenTicked = list.items.length - shown.items.length;
        }
        const isRenaming = editing?.type === "list" && editing.id === list.id;
        const menuOpen = openMenuId === list.id;
        return `<div class="sl-card${isOpen ? " is-open" : ""}" data-list-id="${list.id}">
            <div class="sl-head">
                <button type="button" class="sl-toggle" aria-expanded="${isOpen}" aria-label="${esc(_t("Toggle list"))}">${ICONS.chevron}</button>
                ${isRenaming
                    ? `<input class="sl-input sl-rename" value="${esc(list.name)}" maxlength="100">`
                    : `<button type="button" class="sl-name">${esc(list.name)}</button>`}
                ${list.shared ? `<span class="sl-shared-icon" title="${esc(list.mine ? _t("Shared with your household") : _t("Shared by {name}", { name: list.owner_name }))}" aria-label="${esc(_t("Shared"))}">${ICONS.people}</span>` : ""}
                ${list.shared && !list.mine ? `<span class="sl-from">${esc(list.owner_name)}</span>` : ""}
                <span class="sl-count">${done}/${list.items.length}</span>
                <button type="button" class="sl-icon-btn sl-menu-btn" aria-label="${esc(_t("List options"))}">${ICONS.dots}</button>
            </div>
            ${menuOpen ? `<div class="sl-menu">
                <button type="button" data-action="rename">${esc(_t("Rename"))}</button>
                <button type="button" data-action="aisles">${esc(list.group_by_aisle ? _t("Show as added") : _t("Group by aisle"))}</button>
                <button type="button" data-action="pantry">${esc(list.add_to_pantry ? _t("Ticked → pantry: On") : _t("Ticked → pantry: Off"))}</button>
                ${list.mine && household && !household.paused
                    ? `<button type="button" data-action="share">${esc(list.shared ? _t("Make private") : _t("Share with {name}", { name: household.name }))}</button>` : ""}
                <button type="button" data-action="copy">${esc(_t("Copy as text"))}</button>
                <button type="button" data-action="clear"${done ? "" : " disabled"}>${esc(_t("Clear checked ({n})", { n: done }))}</button>
                ${list.mine
                    ? `<button type="button" data-action="delete" class="sl-danger">${esc(confirmDeleteId === list.id ? _t("Click again to delete") : _t("Delete list"))}</button>`
                    : `<p class="sl-menu-note">${esc(_t("Only {name} can delete or unshare this list.", { name: list.owner_name }))}</p>`}
            </div>` : ""}
            ${isOpen ? `<div class="sl-body">
                ${!list.items.length
                    ? `<p class="sl-muted sl-empty-items">${esc(_t("No items yet."))}</p>`
                    : list.group_by_aisle
                        ? renderGrouped(shown)
                        : `<ul class="sl-items">${shown.items.map((i) => renderItem(i)).join("")}</ul>`}
                ${hiddenTicked ? `<button type="button" class="sl-show-more" data-show="ticked" data-list-id="${list.id}">${esc(_tn(hiddenTicked, "Show {n} more ticked item", "Show {n} more ticked items"))}</button>` : ""}
                <form class="sl-add-form">
                    <input class="sl-input sl-add-input" placeholder="${esc(_t("Add an item…"))}" maxlength="300" aria-label="${esc(_t("Add an item"))}">
                </form>
            </div>` : ""}
        </div>`;
    }

    // Lists newest-first; after the first LIST_CARDS only open ones, until "Show more lists"
    function visibleLists() {
        return listsShowAll ? lists : lists.filter((l, i) => i < LIST_CARDS || expanded.has(l.id));
    }
    function hiddenLists() {
        return lists.length - visibleLists().length;
    }

    function render() {
        const focused = document.activeElement;
        const keepAddFocus = focused?.classList.contains("sl-add-input") ? focused.closest(".sl-card")?.dataset.listId : null;
        // A live update can re-render while someone is typing a new item: keep what they typed
        const typed = new Map([...panel.querySelectorAll(".sl-add-input")].filter((i) => i.value)
            .map((i) => [i.closest(".sl-card")?.dataset.listId, i.value]));
        const newName = document.getElementById("sl-new-name")?.value;
        renderPending = false;

        panel.innerHTML = `${offlineBanner()}${householdStrip({ invite: true })}
            <div class="sl-toolbar">
                ${creating
                    ? `<form id="sl-new-form" class="sl-new-form"><input class="sl-input" id="sl-new-name" placeholder="${esc(_t("List name"))}" maxlength="100"></form>`
                    : `<button type="button" id="sl-new-btn" class="sl-new-btn">${ICONS.plus} ${esc(_t("New list"))}</button>`}
            </div>
            ${lists.length
                ? visibleLists().map(renderList).join("") + (hiddenLists() ? `<button type="button" class="sl-show-more" data-show="lists" data-auto>${esc(_tn(hiddenLists(), "Show {n} more list", "Show {n} more lists"))}</button>` : "")
                : `<div class="sl-empty"><div class="sl-empty-icon">🛒</div><p>${esc(_t("No shopping lists yet."))}</p><p class="sl-muted">${esc(_t("Create one, or use “Add to shopping list” on any recipe."))}</p></div>`}`;

        typed.forEach((value, listId) => {
            const input = panel.querySelector(`.sl-card[data-list-id="${listId}"] .sl-add-input`);
            if (input) input.value = value;
        });
        if (creating) {
            const nameInput = document.getElementById("sl-new-name");
            if (nameInput && newName) nameInput.value = newName;
            nameInput?.focus();
        }
        if (flashIds.size) setTimeout(() => flashIds.clear(), 1700);
        if (editing) {
            const input = panel.querySelector(editing.type === "item" ? ".sl-item-edit" : ".sl-rename");
            if (input) { input.focus(); input.select(); }
        }
        if (keepAddFocus) panel.querySelector(`.sl-card[data-list-id="${keepAddFocus}"] .sl-add-input`)?.focus();
        watchShowMore(panel);
        sortPendingAisles();
    }

    // Items the keyword classifier couldn't place get sorted by one AI call per list, only in aisle view
    function sortPendingAisles() {
        if (isOffline()) return;
        lists.forEach((list) => {
            if (!list.group_by_aisle || !expanded.has(list.id)) return;
            if (!list.items.some((i) => !i.checked && !i.aisle)) { sortRequested.delete(list.id); return; }
            if (sortRequested.has(list.id)) return;
            sortRequested.add(list.id);
            api(`${list.id}/sort-aisles/`, {}).then((data) => {
                upsert(data.list);
                sortRequested.delete(list.id);
                render();
            }).catch(() => {
                // Show them under "Other" rather than retrying on every render (the server keeps them unsorted)
                list.items.forEach((i) => { if (!i.aisle) i.aisle = "other"; });
                render();
            });
        });
    }

    // ── Mutations ──────────────────────────────────────────────
    async function mutate(path, body, { rerender = true } = {}) {
        if ((isOffline() || queue.length) && canQueue(path)) {
            // Offline, or earlier offline changes still waiting: keep everything in order
            const result = queueChange(path, body);
            if (rerender) render();
            return result;
        }
        try {
            const data = await api(path, body);
            if (data.list) upsert(data.list);
            if (rerender) render();
            return data;
        } catch (err) {
            if (err.network && canQueue(path)) {
                const result = queueChange(path, body);
                if (rerender) render();
                return result;
            }
            toast(err.message);
            if (rerender) render();
            throw err;
        }
    }

    async function createList(name, items = []) {
        const data = await mutate("create/", { name, items });
        expanded.add(data.list.id);
        saveExpanded();
        if (!panel.classList.contains("hidden")) render();
        return data;
    }

    function listAsText(list) {
        const line = (i) => `${i.checked ? "[x]" : "[ ]"} ${i.text}`;
        if (!list.group_by_aisle) return [list.name, ...list.items.map(line)].join("\n");
        const lines = [list.name];
        aisles.forEach((a) => {
            const items = list.items.filter((i) => !i.checked && (i.aisle || "other") === a.key);
            if (items.length) lines.push("", `${a.emoji} ${a.label}`, ...items.map(line));
        });
        const done = list.items.filter((i) => i.checked);
        if (done.length) lines.push("", "✓ " + _t("In cart"), ...done.map(line));
        return lines.join("\n");
    }

    function commitItemEdit(input) {
        const itemId = Number(input.closest(".sl-item").dataset.itemId);
        if (editing?.type !== "item" || editing.id !== itemId) return;   // already committed (Enter, then blur)
        const text = input.value.trim();
        editing = null;
        const original = lists.flatMap((l) => l.items).find((i) => i.id === itemId);
        if (!text || text === original?.text) { render(); return; }
        mutate(`items/${itemId}/update/`, { text }).catch(() => {});
    }

    function commitRename(input) {
        const listId = Number(input.closest(".sl-card").dataset.listId);
        if (editing?.type !== "list" || editing.id !== listId) return;
        const name = input.value.trim();
        editing = null;
        if (!name || name === findList(listId)?.name) { render(); return; }
        mutate(`${listId}/rename/`, { name }).catch(() => {});
    }

    // ── Events (delegated) ─────────────────────────────────────
    panel.addEventListener("click", (e) => {
        const target = e.target;
        if (target.closest("#sl-new-btn")) {
            creating = true; openMenuId = null; render(); return;
        }
        const card = target.closest(".sl-card");
        if (!card) return;
        const listId = Number(card.dataset.listId);
        const list = findList(listId);

        if (target.closest(".sl-toggle") || target.closest(".sl-name")) {
            expanded.has(listId) ? expanded.delete(listId) : expanded.add(listId);
            saveExpanded();
            render();
            return;
        }
        if (target.closest(".sl-menu-btn")) {
            openMenuId = openMenuId === listId ? null : listId;
            confirmDeleteId = null;
            render();
            return;
        }
        const action = target.closest(".sl-menu [data-action]")?.dataset.action;
        if (action) {
            if (action === "rename") {
                openMenuId = null; editing = { type: "list", id: listId }; render();
            } else if (action === "aisles") {
                openMenuId = null;
                list.group_by_aisle = !list.group_by_aisle;   // optimistic
                expanded.add(listId); saveExpanded();
                render();
                mutate(`${listId}/update/`, { group_by_aisle: list.group_by_aisle }).catch(() => {});
            } else if (action === "pantry") {
                openMenuId = null;
                list.add_to_pantry = !list.add_to_pantry;   // optimistic
                render();
                mutate(`${listId}/update/`, { add_to_pantry: list.add_to_pantry }).catch(() => {});
                toast(list.add_to_pantry ? _t("Ticked items will be added to your pantry") : _t("Ticked items won't be added to your pantry"));
            } else if (action === "share") {
                openMenuId = null;
                const shared = !list.shared;
                mutate(`${listId}/update/`, { shared }).then(() => {
                    toast(shared ? _t("Shared “{list}” with {name}", { list: list.name, name: household?.name || _t("your household") }) : _t("“{list}” is private now", { list: list.name }));
                }).catch(() => {});
            } else if (action === "copy") {
                openMenuId = null; render();
                navigator.clipboard?.writeText(listAsText(list)).then(() => toast(_t("List copied")), () => toast(_t("Couldn't copy")));
            } else if (action === "clear") {
                openMenuId = null;
                mutate(`${listId}/clear-checked/`, {}).catch(() => {});
            } else if (action === "delete") {
                if (confirmDeleteId !== listId) { confirmDeleteId = listId; render(); return; }
                openMenuId = null; confirmDeleteId = null;
                mutate(`${listId}/delete/`, {}, { rerender: false }).then(() => {
                    lists = lists.filter((l) => l.id !== listId);
                    expanded.delete(listId); saveExpanded();
                    render();
                    toast(_t("Deleted “{list}”", { list: list.name }));
                }).catch(() => {});
            }
            return;
        }

        const chip = target.closest(".sl-aisle-chip");
        if (chip) {
            const itemId = Number(chip.closest(".sl-move-row").dataset.itemId);
            const item = list.items.find((i) => i.id === itemId);
            movingItemId = null;
            if (item && item.aisle !== chip.dataset.aisle) {
                item.aisle = chip.dataset.aisle;   // optimistic
                mutate(`items/${itemId}/update/`, { aisle: chip.dataset.aisle }).catch(() => {});
            }
            render();
            return;
        }

        const itemEl = target.closest(".sl-item");
        if (!itemEl) return;
        const itemId = Number(itemEl.dataset.itemId);
        const item = list.items.find((i) => i.id === itemId);
        if (itemId < 0) { toast(_t("Added offline — you can change it once it syncs")); return; }

        if (target.closest(".sl-check")) {
            item.checked = !item.checked;   // optimistic
            render();
            mutate(`items/${itemId}/update/`, { checked: item.checked }).then((data) => {
                if (!data.pantry) return;
                pantry.loaded = false;   // ticking added / removed pantry items
                if (Array.isArray(data.pantry) && data.pantry.length) toast(_t("Added {items} to your pantry", { items: data.pantry.join(", ") }));
                if (!pantryPanel?.classList.contains("hidden")) loadPantry(true).then(renderPantry);
            }).catch(() => {});
        } else if (target.closest(".sl-item-move")) {
            movingItemId = movingItemId === itemId ? null : itemId;
            render();
        } else if (target.closest(".sl-item-delete")) {
            list.items = list.items.filter((i) => i.id !== itemId);
            render();
            mutate(`items/${itemId}/delete/`, {}).catch(() => {});
        } else if (target.closest(".sl-text")) {
            editing = { type: "item", id: itemId };
            render();
        }
    });

    panel.addEventListener("submit", (e) => {
        e.preventDefault();
        const form = e.target;
        if (form.id === "sl-new-form") {
            const name = form.querySelector("input").value.trim();
            creating = false;
            if (!name) { render(); return; }
            createList(name).catch(() => {});
            return;
        }
        if (form.classList.contains("sl-add-form")) {
            const input = form.querySelector("input");
            const text = input.value.trim();
            if (!text) return;
            const listId = Number(form.closest(".sl-card").dataset.listId);
            input.value = "";
            mutate(`${listId}/items/`, { items: [text] }).then((data) => {
                if (data.skipped) toast(_t("Already on the list"));
            }).catch(() => {});
        }
    });

    panel.addEventListener("keydown", (e) => {
        const input = e.target;
        if (e.key === "Escape") {
            if (input.id === "sl-new-name") { creating = false; render(); }
            else if (input.classList.contains("sl-item-edit") || input.classList.contains("sl-rename")) { editing = null; render(); }
            return;
        }
        if (e.key !== "Enter") return;
        if (input.classList.contains("sl-item-edit")) { e.preventDefault(); commitItemEdit(input); }
        else if (input.classList.contains("sl-rename")) { e.preventDefault(); commitRename(input); }
    });

    panel.addEventListener("focusout", (e) => {
        const input = e.target;
        // Commit inline edits when focus leaves the field (Enter/Escape already re-rendered it away)
        if (!input.isConnected) return;
        if (input.classList.contains("sl-item-edit")) commitItemEdit(input);
        else if (input.classList.contains("sl-rename")) commitRename(input);
        else if (input.id === "sl-new-name" && !input.value.trim()) { creating = false; render(); }
    });

    document.addEventListener("click", (e) => {
        if (openMenuId !== null && !e.target.closest(".sl-menu") && !e.target.closest(".sl-menu-btn")) {
            openMenuId = null; confirmDeleteId = null; render();
        }
    });

    // ── Recipe picker ("Add to shopping list") ─────────────────
    let picker = null;

    function closePicker() {
        picker?.remove();
        picker = null;
    }

    // Keep the picker anchored to its button; close it once the button scrolls out of view
    function positionPicker() {
        if (!picker) return;
        const rect = picker.anchor.getBoundingClientRect();
        if (!picker.anchor.isConnected || rect.bottom < 0 || rect.top > window.innerHeight) { closePicker(); return; }
        const width = 260;
        const height = Math.min(picker.offsetHeight || 280, 280);
        picker.style.width = `${width}px`;
        picker.style.left = `${Math.max(8, Math.min(rect.right - width, window.innerWidth - width - 8))}px`;
        const below = rect.bottom + 6;
        picker.style.top = `${below + height > window.innerHeight ? Math.max(8, rect.top - 6 - height) : below}px`;
    }

    async function addToList(listId, recipeName, items) {
        const data = listId === "new"
            ? await createList(recipeName, items)
            : await mutate(`${listId}/items/`, { items }, { rerender: !panel.classList.contains("hidden") });
        if (data.queued) {
            const list = findList(listId);
            toast(_tn(items.length, "Offline — {n} item will be added to “{list}” when you reconnect", "Offline — {n} items will be added to “{list}” when you reconnect", { list: list?.name }));
            return list;
        }
        const name = data.list.name;
        const skipped = data.skipped ? " " + _t("({n} already there)", { n: data.skipped }) : "";
        toast(_tn(data.added, "Added {n} item to “{list}”", "Added {n} items to “{list}”", { list: name }) + skipped);
        return data.list;
    }

    async function openPicker(anchor, { name, items }) {
        const sameAnchor = picker?.anchor === anchor;
        closePicker();
        if (sameAnchor) return;   // second click on the same button just closes it
        if (!items.length) { toast(_t("No ingredients to add")); return; }
        const recipeName = name || _t("Shopping list");

        picker = document.createElement("div");
        picker.anchor = anchor;
        picker.className = "sl-picker";
        picker.innerHTML = `<p class="sl-picker-title">Add ${items.length} item${items.length === 1 ? "" : "s"} to…</p>
            <button type="button" class="sl-picker-option sl-picker-new" data-list="new">${ICONS.plus}<span>New list: “${esc(recipeName)}”</span></button>
            <div class="sl-picker-lists"><p class="sl-picker-muted">${esc(_t("Loading lists…"))}</p></div>`;
        document.body.appendChild(picker);

        positionPicker();

        picker.addEventListener("click", async (e) => {
            const option = e.target.closest(".sl-picker-option");
            if (!option) return;
            const listId = option.dataset.list === "new" ? "new" : Number(option.dataset.list);
            closePicker();
            const original = anchor.textContent;
            anchor.disabled = true;
            anchor.textContent = _t("Adding…");
            try {
                await addToList(listId, recipeName, items);
                anchor.textContent = "✓ " + _t("Added to list");
            } catch {
                anchor.textContent = original;
            } finally {
                setTimeout(() => { anchor.textContent = original; anchor.disabled = false; }, 2500);
            }
        });

        const current = picker;
        try {
            await load();
            if (picker !== current) return;   // closed while loading
            const container = picker.querySelector(".sl-picker-lists");
            container.innerHTML = lists.length
                ? lists.map((l) => `<button type="button" class="sl-picker-option" data-list="${l.id}">
                        <span class="sl-picker-name">${esc(l.name)}</span><span class="sl-picker-count">${l.items.length}</span>
                    </button>`).join("")
                : `<p class="sl-picker-muted">${esc(_t("No lists yet."))}</p>`;
            positionPicker();   // height changed
        } catch {
            if (picker === current) picker.querySelector(".sl-picker-lists").innerHTML = `<p class="sl-picker-muted">${esc(_t("Couldn't load lists."))}</p>`;
        }
    }

    document.addEventListener("click", (e) => {
        // Clicks on the picker's own button are handled by openPicker (toggle), not here
        if (picker && !picker.contains(e.target) && !picker.anchor.contains(e.target)) closePicker();
    });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") closePicker(); });
    window.addEventListener("resize", positionPicker);
    document.getElementById("message-list")?.addEventListener("scroll", positionPicker, { passive: true });

    // ── Pantry tab ─────────────────────────────────────────────
    const pantry = { items: [], loaded: false, loading: null, confirmClear: false, editingExpiryId: null, editingQtyId: null,
                     showAll: false, keepNames: new Set() };   // keepNames: just added here, always drawn

    // ── Quantities ──
    // Plain counts ("6") and counts with a unit ("2 cans") can be stepped with − / +
    const COUNT_RE = /^(\d+)(\s*[^\d\s].*)?$/;
    function stepQuantity(qty, delta) {
        const m = String(qty || "").trim().match(COUNT_RE);
        if (!m) return null;
        const n = Math.max(0, Number(m[1]) + delta);
        return n ? `${n}${m[2] || ""}` : "";
    }

    // ── Use-by dates ──
    const USE_SOON_DAYS = 2;   // matches shopping/expiry.py
    const EXPIRY_PICKS = [[_t("Today"), 0], [_t("Tomorrow"), 1], [_t("3 days"), 3], [_t("1 week"), 7], [_t("2 weeks"), 14], [_t("1 month"), 30]];

    const isoDate = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    function inDays(n) {
        const d = new Date();
        d.setHours(0, 0, 0, 0);
        d.setDate(d.getDate() + n);
        return isoDate(d);
    }
    function daysLeft(iso) {
        if (!iso) return null;
        const [y, m, d] = iso.split("-").map(Number);
        const today = new Date();
        today.setHours(0, 0, 0, 0);
        return Math.round((new Date(y, m - 1, d) - today) / 86400000);
    }
    // {label, cls, title} for an item's date chip
    function expiryChip(item) {
        const left = daysLeft(item.expires_on);
        if (left === null) return { label: "—", cls: "is-none", title: _t("Add a use-by date") };
        const [y, m, d] = item.expires_on.split("-").map(Number);
        const dateText = new Date(y, m - 1, d).toLocaleDateString(undefined, { month: "short", day: "numeric" });
        const label = left < 0 ? _t("Expired") : left === 0 ? _t("Use today") : left === 1 ? _t("1 day") : left <= 6 ? _t("{n} days", { n: left }) : dateText;
        const cls = left <= 0 ? "is-urgent" : left <= USE_SOON_DAYS ? "is-soon" : "is-later";
        const est = item.expiry_estimated;
        return { label: (est ? "~" : "") + label, cls: cls + (est ? " is-estimate" : ""),
                 title: est ? _t("Estimated use-by {date} — click to change", { date: dateText }) : _t("Use by {date} — click to change", { date: dateText }) };
    }
    const isUseSoon = (item) => { const left = daysLeft(item.expires_on); return left !== null && left <= USE_SOON_DAYS; };

    async function loadPantry(force = false) {
        if (pantry.loaded && !force) return pantry.items;
        if (!pantry.loading) {
            pantry.loading = api("pantry/").then((data) => {
                pantry.items = data.items;
                if (data.aisles?.length) aisles = data.aisles;
                saveSnapshot("pantry", { items: data.items, aisles: aisles, household: data.household });
                pantry.loaded = true;
                setHousehold(data.household);
                queue.forEach(applyLocal);
                return pantry.items;
            }).finally(() => { pantry.loading = null; });
        }
        return pantry.loading;
    }

    function renderPantry() {
        if (!pantryPanel) return;
        const focusAdd = document.activeElement?.id === "pantry-add-input";
        const focusQty = document.activeElement?.classList.contains("pantry-qty-input");
        const count = pantry.items.length;
        const soon = pantry.items.filter(isUseSoon).sort((a, b) => a.expires_on.localeCompare(b.expires_on));
        const groups = [
            ...(soon.length ? [{ key: "soon", emoji: "⏰", label: _t("Use soon"), items: soon, cls: " pantry-soon-title" }] : []),
            ...aisles.map((a) => ({
                ...a, items: pantry.items.filter((i) => !isUseSoon(i) && (i.aisle || "other") === a.key),
            })),
        ].filter((g) => g.items.length);
        // Big pantry: draw the first PANTRY_ROWS rows (in group order), plus anything just added or being edited
        let hiddenPantry = 0;
        if (count > PANTRY_ROWS && !pantry.showAll) {
            let budget = PANTRY_ROWS;
            groups.forEach((g) => {
                g.items = g.items.filter((i) => budget-- > 0 || i.pending || pantry.keepNames.has(i.name.toLowerCase())
                    || pantry.editingQtyId === i.id || pantry.editingExpiryId === i.id);
            });
            hiddenPantry = count - groups.reduce((n, g) => n + g.items.length, 0);
            groups.splice(0, groups.length, ...groups.filter((g) => g.items.length));
        }
        const itemRow = (i) => {
            const chip = expiryChip(i);
            const editing = pantry.editingExpiryId === i.id;
            const qtyCell = pantry.editingQtyId === i.id
                ? `<span class="pantry-qty-edit">
                        ${stepQuantity(i.quantity, 1) !== null ? `<button type="button" class="pantry-qty-step" data-qty-step="-1" aria-label="${esc(_t("One less"))}">−</button>` : ""}
                        <input class="pantry-qty-input" value="${esc(i.quantity || "")}" maxlength="40" placeholder="${esc(_t("e.g. 500 g"))}" aria-label="${esc(_t("Quantity of {item}", { item: i.name }))}">
                        ${stepQuantity(i.quantity, 1) !== null ? `<button type="button" class="pantry-qty-step" data-qty-step="1" aria-label="${esc(_t("One more"))}">+</button>` : ""}
                   </span>`
                : `<button type="button" class="pantry-qty${i.quantity ? "" : " is-none"}" title="${esc(i.quantity ? _t("Change quantity") : _t("Add a quantity"))}"
                           aria-label="${esc(_t("Quantity of {item}: {qty}", { item: i.name, qty: i.quantity || _t("none") }))}">${i.quantity ? esc(i.quantity) : "—"}</button>`;
            return `<li class="sl-item pantry-item${i.pending ? " is-pending" : ""}${pantry.editingQtyId === i.id ? " is-editing-qty" : ""}" data-pantry-id="${i.id}">
                    <span class="pantry-cell"><span class="sl-text">${esc(i.name)}</span></span>
                    <span class="pantry-cell">${qtyCell}</span>
                    <span class="pantry-cell pantry-cell-date"><button type="button" class="pantry-expiry ${chip.cls}${editing ? " is-active" : ""}" title="${esc(chip.title)}"
                            aria-expanded="${editing}" aria-label="${esc(_t("Use-by date for {item}: {date}", { item: i.name, date: chip.label }))}">${esc(chip.label)}</button></span>
                    <button type="button" class="sl-icon-btn sl-item-delete pantry-delete pantry-row-delete" aria-label="${esc(_t("Remove {item}", { item: i.name }))}">${ICONS.x}</button>
                </li>${editing ? `<li class="pantry-expiry-editor" data-pantry-id="${i.id}">
                    ${EXPIRY_PICKS.map(([label, n]) => `<button type="button" class="sl-aisle-chip${i.expires_on === inDays(n) ? " is-current" : ""}" data-expiry-days="${n}">${label}</button>`).join("")}
                    <input type="date" class="pantry-expiry-input" value="${i.expires_on || ""}" aria-label="${esc(_t("Pick a date"))}">
                    ${i.expires_on ? `<button type="button" class="pantry-expiry-clear" data-expiry-clear>${esc(_t("No date"))}</button>` : ""}
                    <button type="button" class="pantry-delete pantry-editor-delete">Remove ${esc(i.name)}</button>
                </li>` : ""}`;
        };
        const typedAdd = document.getElementById("pantry-add-input")?.value || "";
        pantryRenderPending = false;
        pantry.rendering = true;   // replacing the DOM blurs the quantity box; that isn't the user leaving it
        pantryPanel.innerHTML = `${offlineBanner()}${householdStrip()}
            <form id="pantry-add-form" class="px-1 pb-2">
                <input id="pantry-add-input" class="sl-input py-2" maxlength="500" autocomplete="off"
                       placeholder="${esc(_t("Add items, e.g. eggs, rice, garlic"))}" aria-label="${esc(_t("Add to pantry"))}">
            </form>
            <a href="/chat/?pantry=1" class="pantry-cook-btn${count ? "" : " is-disabled"}"${count ? "" : ' aria-disabled="true" tabindex="-1"'}>
                🧺 ${esc(_t("Cook with my pantry"))}${count ? ` <span>${count}</span>` : ""}
            </a>
            ${soon.length ? `<a href="/chat/?pantry=expiring" class="pantry-soon-btn">⏰ ${esc(_t("Use up what's expiring"))} <span>${soon.length}</span></a>` : ""}
            ${count ? `<ul class="sl-items is-grouped pantry-items">
                <li class="pantry-head" aria-hidden="true"><span>${esc(_t("Item"))}</span><span>${esc(_t("Qty"))}</span><span>${esc(_t("Use by"))}</span></li>${groups.map((g) =>
                `<li class="sl-group-title${g.cls || ""}"><span>${g.emoji}</span>${esc(g.label)}</li>` +
                g.items.map(itemRow).join("")
            ).join("")}</ul>
            ${hiddenPantry ? `<button type="button" class="sl-show-more" data-show="pantry" data-auto>${esc(_tn(hiddenPantry, "Show {n} more item", "Show {n} more items"))}</button>` : ""}
            <div class="pantry-footer">
                <p class="sl-muted">${esc(_t("Ticked shopping-list items are added here automatically. Dates marked ~ are estimates — tap one to set the real date."))}</p>
                <button type="button" id="pantry-clear-btn" class="pantry-clear">${esc(pantry.confirmClear ? _t("Click again to clear") : _t("Clear pantry"))}</button>
            </div>`
            : `<div class="sl-empty"><div class="sl-empty-icon">🧺</div><p>${esc(household && !household.paused ? _t("The household pantry is empty.") : _t("Your pantry is empty."))}</p>
                <p class="sl-muted">${esc(_t("Add what you have at home, or tick items off a shopping list."))}</p></div>`}`;
        pantry.rendering = false;
        if (typedAdd) document.getElementById("pantry-add-input").value = typedAdd;
        if (focusAdd) document.getElementById("pantry-add-input")?.focus();
        watchShowMore(pantryPanel);
        if (pantry.editingQtyId !== null) {
            const qtyInput = pantryPanel.querySelector(".pantry-qty-input");
            qtyInput?.focus();
            if (!focusQty) qtyInput?.select();   // just opened: select so typing replaces it
        }
    }

    async function pantryMutate(path, body) {
        const full = `pantry/${path}`;
        if ((isOffline() || queue.length) && canQueue(full)) {
            const result = queueChange(full, body);
            renderPantry();
            return { ...result, added: body?.items || [] };
        }
        try {
            const data = await api(full, body);
            pantry.items = data.items;
            pantry.loaded = true;
            renderPantry();
            return data;
        } catch (err) {
            if (err.network && canQueue(full)) {
                const result = queueChange(full, body);
                renderPantry();
                return { ...result, added: body?.items || [] };
            }
            toast(err.message);
            throw err;
        }
    }

    pantryPanel?.addEventListener("submit", (e) => {
        e.preventDefault();
        const input = document.getElementById("pantry-add-input");
        const items = input.value.split(/[,\n]/).map((s) => s.trim()).filter(Boolean);
        if (!items.length) return;
        input.value = "";
        items.forEach((name) => pantry.keepNames.add(name.toLowerCase()));   // stay visible in a long pantry
        pantryMutate("add/", { items }).then((data) => {
            if (data.updated?.length) toast(_t("Updated {items}", { items: data.updated.join(", ") }));
            else if (!data.added.length) toast(_t("Already in your pantry"));
        }).catch(() => {});
    });

    function setQuantity(id, quantity, { keepEditing = false } = {}) {
        const item = pantry.items.find((i) => i.id === id);
        if (!item) return;
        quantity = quantity.trim().replace(/\s+/g, " ").slice(0, 40);
        if (!keepEditing) pantry.editingQtyId = null;
        if (quantity === (item.quantity || "")) { renderPantry(); return; }
        item.quantity = quantity;   // optimistic
        renderPantry();
        pantryMutate(`${id}/update/`, { quantity }).catch(() => {});
    }

    // Enter / leaving the box saves; Escape cancels
    pantryPanel?.addEventListener("keydown", (e) => {
        const qtyInput = e.target.closest(".pantry-qty-input");
        if (!qtyInput) return;
        if (e.key === "Enter") { e.preventDefault(); qtyInput.blur(); }
        else if (e.key === "Escape") { pantry.editingQtyId = null; renderPantry(); }
    });
    pantryPanel?.addEventListener("focusout", (e) => {
        const qtyInput = e.target.closest(".pantry-qty-input");
        if (!qtyInput || pantry.editingQtyId === null || pantry.rendering) return;
        // Moving to the − / + buttons keeps the editor open
        if (e.relatedTarget?.closest?.(".pantry-qty-edit")) return;
        setQuantity(pantry.editingQtyId, qtyInput.value);
    });

    function setExpiry(id, expiresOn) {
        const item = pantry.items.find((i) => i.id === id);
        if (!item) return;
        Object.assign(item, { expires_on: expiresOn, expiry_estimated: false });   // optimistic
        pantry.editingExpiryId = null;
        renderPantry();
        pantryMutate(`${id}/expiry/`, { expires_on: expiresOn }).catch(() => {});
    }

    pantryPanel?.addEventListener("change", (e) => {
        const dateInput = e.target.closest(".pantry-expiry-input");
        if (dateInput?.value) setExpiry(Number(dateInput.closest(".pantry-expiry-editor").dataset.pantryId), dateInput.value);
    });

    pantryPanel?.addEventListener("click", (e) => {
        if (e.target.closest(".pantry-cook-btn.is-disabled")) { e.preventDefault(); return; }
        const qtyBtn = e.target.closest(".pantry-qty");
        if (qtyBtn) {
            const id = Number(qtyBtn.closest(".pantry-item").dataset.pantryId);
            if (id < 0) { toast(_t("Added offline — you can change it once it syncs")); return; }
            pantry.editingQtyId = id;
            pantry.editingExpiryId = null;
            renderPantry();
            return;
        }
        const step = e.target.closest("[data-qty-step]");
        if (step) {
            const id = Number(step.closest(".pantry-item").dataset.pantryId);
            const typed = step.closest(".pantry-qty-edit").querySelector(".pantry-qty-input").value;
            const next = stepQuantity(typed, Number(step.dataset.qtyStep));
            if (next !== null) setQuantity(id, next, { keepEditing: true });
            return;
        }
        const chip = e.target.closest(".pantry-expiry");
        if (chip) {
            const id = Number(chip.closest(".pantry-item").dataset.pantryId);
            if (id < 0) { toast(_t("Added offline — you can set a date once it syncs")); return; }
            pantry.editingExpiryId = pantry.editingExpiryId === id ? null : id;
            renderPantry();
            return;
        }
        const pick = e.target.closest("[data-expiry-days]");
        if (pick) { setExpiry(Number(pick.closest(".pantry-expiry-editor").dataset.pantryId), inDays(Number(pick.dataset.expiryDays))); return; }
        if (e.target.closest("[data-expiry-clear]")) { setExpiry(Number(e.target.closest(".pantry-expiry-editor").dataset.pantryId), null); return; }
        const del = e.target.closest(".pantry-delete");
        if (del) {
            const id = Number(del.closest("[data-pantry-id]").dataset.pantryId);
            if (id < 0) { toast(_t("Added offline — you can remove it once it syncs")); return; }
            pantry.items = pantry.items.filter((i) => i.id !== id);   // optimistic
            renderPantry();
            pantryMutate(`${id}/delete/`, {}).catch(() => {});
            return;
        }
        if (e.target.closest("#pantry-clear-btn")) {
            if (!pantry.confirmClear) {
                pantry.confirmClear = true;
                renderPantry();
                setTimeout(() => { pantry.confirmClear = false; renderPantry(); }, 3000);
                return;
            }
            pantry.confirmClear = false;
            pantryMutate("clear/", {}).then(() => toast(_t("Pantry cleared"))).catch(() => {});
        }
    });

    // "500 g chicken thighs", "eggs" — for the chat's pantry mode
    async function getPantry() {
        await loadPantry();
        return pantry.items.map((i) => (i.quantity ? `${i.quantity} ${i.name}` : i.name));
    }

    // Names of items to use up first (expired or due within USE_SOON_DAYS)
    async function getExpiring() {
        await loadPantry();
        return pantry.items.filter(isUseSoon).map((i) => i.name);
    }

    // After something outside the sidebar changed the pantry (e.g. "Cooked it")
    function reloadPantry() {
        pantry.loaded = false;
        if (pantryPanel && !pantryPanel.classList.contains("hidden")) loadPantry(true).then(renderPantry).catch(() => {});
    }

    // "Show more" rows: a click draws the rest; [data-auto] ones also do it when scrolled into view
    function showMore(btn) {
        const kind = btn.dataset.show;
        if (kind === "lists") { listsShowAll = true; render(); }
        else if (kind === "pantry") { pantry.showAll = true; renderPantry(); }
        else if (kind === "ticked") { tickedShowAll.add(Number(btn.dataset.listId)); render(); }
    }
    [panel, pantryPanel].forEach((root) => root?.addEventListener("click", (e) => {
        const btn = e.target.closest(".sl-show-more");
        if (btn) showMore(btn);
    }));
    const showMoreObserver = "IntersectionObserver" in window
        ? new IntersectionObserver((entries) => {
            entries.forEach((e) => { if (e.isIntersecting && e.target.isConnected) showMore(e.target); });
        }, { rootMargin: "0px 0px 200px 0px" })
        : null;
    const watched = new Map();   // panel → its observed "Show more" row (replaced on every render)
    function watchShowMore(root) {
        if (!showMoreObserver || !root) return;
        if (watched.has(root)) showMoreObserver.unobserve(watched.get(root));
        const el = root.querySelector(".sl-show-more[data-auto]");
        if (el) { showMoreObserver.observe(el); watched.set(root, el); } else watched.delete(root);
    }

    window.ShoppingLists = { openPicker, openListsTab, showTab, getPantry, getExpiring, reloadPantry };

    // Restore the last-used tab
    let savedTab = "chats";
    try { savedTab = localStorage.getItem(TAB_KEY) || "chats"; } catch { /* storage unavailable */ }
    showTab(savedTab === "lists" || savedTab === "pantry" ? savedTab : "chats");

    // Send anything queued while offline (e.g. the app was closed before the connection came back)
    flushQueue();
})();
