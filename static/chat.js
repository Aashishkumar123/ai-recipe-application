// Chat-page only logic. sidebar.js handles sidebar/modal/profile (loaded via base.html).

const form        = document.getElementById("chat-form");
const input       = document.getElementById("message-input");
const messageList = document.getElementById("message-list");
const welcomeScreen = document.getElementById("welcome-screen");
const sendBtn     = document.getElementById("send-btn");
const newChatBtn  = document.getElementById("new-chat-btn");
const scrollBottomBtn  = document.getElementById("scroll-bottom-btn");

// Phones get a shorter placeholder: the long one doesn't fit the one-line box and gets cut mid-word
const chatInputPlaceholderLong = input?.placeholder || "";
const chatInputNarrow = window.matchMedia("(max-width: 767px)");
function chatInputPlaceholder() {
    return (chatInputNarrow.matches && input?.dataset.placeholderShort) || chatInputPlaceholderLong;
}
if (input) {
    input.placeholder = chatInputPlaceholder();
    chatInputNarrow.addEventListener("change", () => { input.placeholder = chatInputPlaceholder(); });
}

// ── Voice input ──────────────────────────────────────────────────────────────
(function initVoiceInput() {
    const micBtn = document.getElementById("mic-btn");
    if (!micBtn) return;

    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) { micBtn.classList.add("hidden"); return; }

    let listening    = false;
    let finalText    = "";
    let restartTimer = null;

    function setIdle() {
        micBtn.classList.remove("is-recording");
        input.placeholder = chatInputPlaceholder();
    }

    function createAndStart() {
        if (!listening) return;

        const r = new SR();
        r.lang            = navigator.language || "en-US";
        r.interimResults  = true;
        r.continuous      = false;  // false is more reliable; we handle restart manually
        r.maxAlternatives = 1;

        r.onresult = (e) => {
            let interim = "";
            for (let i = e.resultIndex; i < e.results.length; i++) {
                const t = e.results[i][0].transcript;
                if (e.results[i].isFinal) finalText += t + " ";
                else interim = t;
            }
            input.value = (finalText + interim).trimStart();
            input.dispatchEvent(new Event("input"));
        };

        r.onend = () => {
            if (!listening) { setIdle(); return; }
            restartTimer = setTimeout(createAndStart, 200);
        };

        r.onerror = (e) => {
            if (e.error === "no-speech") return;
            if (e.error === "aborted")   return;
            listening = false;
            setIdle();
            console.warn("Voice input error:", e.error);
        };

        try { r.start(); } catch (err) { console.warn("SR start failed:", err); }
    }

    micBtn.addEventListener("click", () => {
        if (abortController) return;
        if (listening) {
            listening = false;
            clearTimeout(restartTimer);
            setIdle();
            return;
        }
        finalText = "";
        listening = true;
        micBtn.classList.add("is-recording");
        input.placeholder = _t("Listening…");
        createAndStart();
    });
}());
// ─────────────────────────────────────────────────────────────────────────────

// ── Scroll-to-bottom button ──────────────────────────────────────────────────
function _updateScrollBtn() {
    if (!scrollBottomBtn || !messageList) return;
    const dist = messageList.scrollHeight - messageList.scrollTop - messageList.clientHeight;
    scrollBottomBtn.classList.toggle("is-visible", dist > 200);
}
messageList?.addEventListener("scroll", _updateScrollBtn, { passive: true });
scrollBottomBtn?.addEventListener("click", () => {
    messageList?.scrollTo({ top: messageList.scrollHeight, behavior: "smooth" });
});
// ─────────────────────────────────────────────────────────────────────────────

// True if server pre-rendered history or user already sent a message this session
let hasMessages = document.querySelectorAll(".chat-msg").length > 0;

// Track the active chat UUID (null = new chat not yet persisted)
let currentChatId = (function () {
    const parts = window.location.pathname.replace(/\/$/, "").split("/");
    const last = parts[parts.length - 1];
    return last.length === 36 ? last : null;
}());

// AbortController for the active stream (null when idle)
let abortController = null;

// Temporary chat: nothing is saved on the server, so the page keeps the turns and sends them back
let temporaryChat = window.START_TEMPORARY === true;
let tempHistory   = [];   // [{role: "user"|"bot", content}]

// Image-to-recipe mode state (set by initImageRecipeMode)
let imageActive      = false;
let imagePendingFile = null;
let exitImageMode    = () => {};

// SVG icons
const sendIconSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="m22 2-7 20-4-9-9-4 20-7z"/><path d="M22 2 11 13"/></svg>`;
const stopIconSvg = `<svg width="11" height="11" viewBox="0 0 24 24" fill="currentColor"><rect x="4" y="4" width="16" height="16" rx="2.5"/></svg>`;

// Unit converter — metric/imperial toggle
const UNIT_TOGGLE_KEY = "recipeUnitPref";
const IMP_TO_MET = {
  cup: { factor: 240, to: "ml" }, cups: { factor: 240, to: "ml" },
  tablespoon: { factor: 15, to: "ml" }, tablespoons: { factor: 15, to: "ml" }, tbsp: { factor: 15, to: "ml" },
  teaspoon:   { factor: 5,  to: "ml" }, teaspoons:   { factor: 5,  to: "ml" }, tsp:  { factor: 5,  to: "ml" },
  "fl oz": { factor: 30, to: "ml" },
  oz:      { factor: 28, to: "g"  },
  lb:      { factor: 454, to: "g" }, pound: { factor: 454, to: "g" }, pounds: { factor: 454, to: "g" },
};
const QTY_UNIT_RE = /^((?:\d+\s+)?\d+\/\d+|\d*[.,]?\d+|[¼½¾⅓⅔⅛⅜⅝⅞])\s*(fl oz|tablespoons?|tbsp|teaspoons?|tsp|cups?|oz|lbs?|pounds?|ml|g|kg|liters?|litres?|l)\b/i;

// Switch the send button between send-mode and stop-mode
function setStopMode(on) {
    if (!sendBtn) return;
    if (on) {
        sendBtn.type = "button";
        sendBtn.innerHTML = stopIconSvg;
        sendBtn.title = _t("Stop generating");
        sendBtn.classList.add("is-stop");
        sendBtn.disabled = false;
    } else {
        sendBtn.type = "submit";
        sendBtn.innerHTML = sendIconSvg;
        sendBtn.title = "";
        sendBtn.classList.remove("is-stop");
        sendBtn.disabled = false;
        abortController = null;
    }
}

// Stop button click (only active while streaming)
sendBtn?.addEventListener("click", () => {
    if (abortController) abortController.abort();
});

// Auto-resize textarea
input?.addEventListener("input", () => {
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight, 160) + "px";
});

// Submit on Enter (Shift+Enter adds newline)
input?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); }
});

// Empty chat: greet by the time of day on the visitor's clock and show that meal's ideas
(function greetByMeal() {
    const hour = new Date().getHours();
    const meal = hour >= 5 && hour < 11 ? "breakfast" : hour < 16 && hour >= 11 ? "lunch" : hour < 22 && hour >= 16 ? "dinner" : "late";
    const copy = {
        breakfast: [_t("Good morning"), _t("What's for breakfast?"), _t("breakfast")],
        lunch:     [_t("Good afternoon"), _t("What's for lunch?"), _t("lunch")],
        dinner:    [_t("Good evening"), _t("What's for dinner?"), _t("dinner")],
        late:      [_t("Still up"), _t("Fancy a late-night bite?"), _t("a late bite")],
    }[meal];
    const hello = document.getElementById("welcome-hello");
    if (hello) hello.textContent = hello.dataset.name ? _t("{greeting}, {name}", { greeting: copy[0], name: hello.dataset.name }) : copy[0];
    const title = document.getElementById("welcome-title");
    if (title) title.textContent = copy[1];
    document.querySelectorAll("[data-meal-word]").forEach((el) => { el.textContent = copy[2]; });
    document.querySelectorAll(".idea-chip[data-meal]").forEach((chip) => { chip.hidden = chip.dataset.meal !== meal; });
})();

// Today's menu on the empty chat (signed in): breakfast, lunch, snack and dinner, a new set each day.
// The server makes it once a day (/chat/api/todays-meals/); this tab keeps a copy so it shows at once.
(function todaysMenu() {
    const section = document.getElementById("today-menu");
    if (!section) return;
    const grid = document.getElementById("today-menu-grid");
    const shuffleBtn = document.getElementById("today-menu-shuffle");
    const note = document.getElementById("today-menu-note");
    const ideas = document.getElementById("ideas");
    const LABELS = { breakfast: _t("Breakfast"), lunch: _t("Lunch"), snack: _t("Snack"), dinner: _t("Dinner") };
    let shownDay = null;
    let busy = false;

    const pad = (n) => String(n).padStart(2, "0");
    const localDay = () => { const d = new Date(); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`; };
    const cacheKey = (day) => `todays-meals:${section.dataset.owner}:${day}:${window._lang || "en"}`;   // per language
    function mealNow() {
        const h = new Date().getHours();
        return h >= 5 && h < 11 ? "breakfast" : h >= 11 && h < 15 ? "lunch" : h >= 15 && h < 18 ? "snack" : h >= 18 && h < 22 ? "dinner" : "";
    }

    function render(data) {
        const now = mealNow();
        grid.innerHTML = data.meals.map((m) => `
            <div class="meal-card${m.meal === now ? " is-now" : ""}">
                <span class="meal-card-top">
                    <span class="meal-card-meal">${m.meal === now ? '<span class="meal-card-now" aria-hidden="true"></span>' : ""}${escHtml(LABELS[m.meal] || m.meal)}${m.meal === now ? `<span class="meal-card-now-label"> · ${_t("now")}</span>` : ""}</span>
                    ${m.minutes ? `<span>${_t("{n} min", { n: m.minutes })}</span>` : ""}
                </span>
                <button type="button" class="meal-card-go" data-dish="${escHtml(m.title)}" aria-label="${escHtml(_t("{meal}: {dish}. Get the recipe", { meal: LABELS[m.meal] || m.meal, dish: m.title }))}">
                    <span class="meal-card-title"><span class="meal-card-emoji" aria-hidden="true">${escHtml(m.emoji)}</span>${escHtml(m.title)}</span>
                </button>
                ${m.why ? `<span class="meal-card-why">${escHtml(m.why)}</span>` : ""}
                ${m.uses?.length ? `<span class="meal-card-uses">${escHtml(_t("Uses {items}", { items: m.uses.join(", ") }))}</span>` : ""}
                ${m.backup ? `<button type="button" class="meal-card-alt" data-dish="${escHtml(m.backup)}">${escHtml(_t("or {dish}", { dish: m.backup }))}</button>` : ""}
            </div>`).join("");
        grid.removeAttribute("aria-busy");
        // Phones show the cards as a swipeable row: start it at the meal for now
        const current = grid.querySelector(".meal-card.is-now");
        if (current && grid.scrollWidth > grid.clientWidth) grid.scrollLeft = current.offsetLeft - grid.offsetLeft;
        shownDay = data.day;
        shuffleBtn.hidden = !(data.shuffles_left > 0);
        section.hidden = false;
        ideas?.classList.add("has-menu");
    }

    function remember(data) {
        try { sessionStorage.setItem(cacheKey(data.day), JSON.stringify(data)); } catch { /* storage off */ }
    }

    // Can't load: fall back to the fixed ideas for the time of day
    function giveUp() {
        section.hidden = true;
        ideas?.classList.remove("has-menu");
    }

    async function load() {
        const day = localDay();
        if (busy || shownDay === day) return;
        let cached = null;
        try { cached = JSON.parse(sessionStorage.getItem(cacheKey(day)) || "null"); } catch { /* storage off */ }
        if (cached?.meals?.length) render(cached);
        busy = true;
        try {
            const res = await fetch(`/chat/api/todays-meals/?day=${day}`);
            const data = await res.json().catch(() => ({}));
            if (!res.ok || !data.meals?.length) throw new Error(data.error || res.status);
            remember(data);
            // Re-draw only when it changed (another tab's "New ideas", a new language)
            if (JSON.stringify(data) !== JSON.stringify(cached)) render(data);
        } catch {
            if (!cached) giveUp();
        } finally {
            busy = false;
        }
    }

    grid.addEventListener("click", (e) => {
        const btn = e.target.closest("[data-dish]");
        if (!btn || !input || !form) return;
        input.value = btn.dataset.dish;
        input.dispatchEvent(new Event("input"));
        form.requestSubmit();
    });

    shuffleBtn.addEventListener("click", async () => {
        if (busy) return;
        busy = true;
        shuffleBtn.disabled = true;
        shuffleBtn.classList.add("is-busy");
        note.hidden = true;
        try {
            const res = await fetch(`/chat/api/todays-meals/?day=${localDay()}`, {
                method: "POST", headers: { "X-CSRFToken": getCsrfToken() },
            });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) {
                note.textContent = data.error || _t("Couldn't get new ideas. Try again in a moment.");
                note.hidden = false;
                if (res.status === 429) shuffleBtn.hidden = true;
                return;
            }
            remember(data);
            render(data);
        } catch {
            note.textContent = _t("Couldn't get new ideas. Check your connection and try again.");
            note.hidden = false;
        } finally {
            busy = false;
            shuffleBtn.disabled = false;
            shuffleBtn.classList.remove("is-busy");
        }
    });

    // Only fetch while the empty chat is showing; New chat shows it again (and a new day brings a new menu)
    if (document.querySelector(".page-chat.is-empty")) load();
    newChatBtn?.addEventListener("click", () => setTimeout(load, 0));
})();

// Grey placeholder recipe card shown while a reply is being written (CSS: "Skeleton loaders")
function recipeSkeleton(label) {
    const line = (w, extra = "") => `<span class="skel skel-line${extra}" style="width:${w}"></span>`;
    const step = (a, b) => `<div class="rs-step"><span class="skel skel-circle"></span><div class="rs-step-lines">${line(a)}${line(b)}</div></div>`;
    return `<div class="recipe-loading recipe-skeleton" role="status" aria-label="${escHtml(label)}">` +
        `<p class="recipe-loading-text"><span class="recipe-loading-dots"><span></span><span></span><span></span></span>${escHtml(label)}</p>` +
        `<span class="skel rs-title"></span>` +
        line("82%", " rs-sub") +
        `<div class="rs-chips">${'<span class="skel rs-chip"></span>'.repeat(4)}</div>` +
        `<span class="skel rs-head"></span>` +
        `<div class="rs-ing">${["78%", "64%", "86%", "58%", "72%", "66%"].map((w) => line(w)).join("")}</div>` +
        `<span class="skel rs-head"></span>` +
        step("94%", "70%") + step("88%", "52%") + step("91%", "63%") +
        `</div>`;
}

function setEmptyLayout(empty) {
    document.querySelector(".page-chat")?.classList.toggle("is-empty", empty);
}

// ── Incognito (a "temporary" chat on the server: nothing saved) ──
// Turning it on hides the sidebar so the chat fills the window (body.incognito), like a private window.
const tempChatBtn = document.getElementById("temp-chat-btn");

function rememberTempTurn(userText, botText) {
    tempHistory.push({ role: "user", content: userText }, { role: "bot", content: botText });
    tempHistory = tempHistory.slice(-10);   // the server only uses the last 10 anyway
}

// The switch shows on an empty chat, and stays while an incognito chat is open (to leave it)
function refreshTempToggle() {
    if (!tempChatBtn) return;
    tempChatBtn.classList.toggle("hidden", hasMessages && !temporaryChat);
    tempChatBtn.setAttribute("aria-pressed", String(temporaryChat));
    const label = temporaryChat ? _t("Exit incognito") : _t("Incognito");
    tempChatBtn.setAttribute("aria-label", label);
    const text = document.getElementById("temp-chat-label");
    if (text) text.textContent = label;
    tempChatBtn.title = temporaryChat
        ? (hasMessages ? _t("Exit incognito (this chat will be cleared)") : _t("Exit incognito"))
        : _t("Incognito: not saved to your history");
}

function setTemporary(on) {
    temporaryChat = on;
    if (!on) tempHistory = [];
    document.querySelector(".page-chat")?.classList.toggle("is-temporary", on);
    document.body.classList.toggle("incognito", on);
    if (on) window.closeSidebar?.();   // phones: an open drawer would stay over the page
    if (!currentChatId && tempChatBtn) {
        history.replaceState(null, "", on ? "/chat/?incognito=1" : "/chat/");
    }
    refreshTempToggle();
}

tempChatBtn?.addEventListener("click", () => {
    if (abortController) return;   // wait for the reply to finish
    if (temporaryChat && hasMessages) {
        // Leaving an incognito chat throws it away: start a fresh, normal chat
        if (!confirm(_t("Exit incognito? This chat will be cleared."))) return;
        newChatBtn?.click();
        return;
    }
    setTemporary(!temporaryChat);
    input?.focus();
});

if (temporaryChat) setTemporary(true);

document.getElementById("use-up-welcome-btn")?.addEventListener("click", () => startPantryCooking({ useUp: true }));

// Suggestion chip clicks
document.querySelectorAll(".suggestion-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
        const label = chip.querySelector("span.font-semibold");
        input.value = chip.dataset.prompt || (label ? label.textContent.trim() : chip.textContent.trim());
        input.dispatchEvent(new Event("input"));
        form.requestSubmit();
    });
});

// New chat — reset to welcome screen
newChatBtn?.addEventListener("click", () => {
    messageList?.querySelectorAll(".chat-msg").forEach((el) => el.remove());
    document.getElementById("older-messages")?.remove();
    olderCount = 0;
    chatPrompts = [];
    if (welcomeScreen) welcomeScreen.style.display = "";
    setEmptyLayout(true);
    const bgFloaters = document.getElementById("chat-bg-floaters");
    if (bgFloaters) bgFloaters.hidden = true;   // not on the empty chat
    hasMessages = false;
    currentChatId = null;
    history.pushState(null, "", "/chat/");
    setTemporary(false);
    updateHeaderTitle("");
    // Clear active highlight from sidebar
    document.querySelectorAll("#sidebar-history a").forEach((a) => {
        a.className = "flex items-center px-3 py-2 text-xs rounded-md truncate transition-colors text-zinc-500 hover:bg-zinc-800/80 hover:text-zinc-200";
    });
    document.querySelectorAll("#sidebar-history .chat-item").forEach((item) => {
        item.classList.remove("bg-zinc-800/60");
    });
    document.querySelectorAll("#sidebar-history .chat-menu-btn").forEach((btn) => {
        btn.classList.remove("opacity-100");
        btn.classList.add("opacity-0");
    });
    if (input) { input.value = ""; input.style.height = "auto"; input.focus(); }
    document.getElementById("share-btn")?.classList.add("hidden");
});

function getCsrfToken() {
    return document.querySelector("[name=csrfmiddlewaretoken]").value;
}

// ── Header chat title ────────────────────────────────────────────────────────
const titleWrap    = document.getElementById("chat-title-wrap");
const titleDisplay = document.getElementById("chat-title-display");
const titlePencil  = document.getElementById("chat-title-pencil");
const titleInput   = document.getElementById("chat-title-input");
const msgCountBadge   = document.getElementById("msg-count-badge");
const msgCountText    = document.getElementById("msg-count-text");
const msgNavDropdown  = document.getElementById("msg-nav-dropdown");
let   _liveMsgCounter = 0;
// Messages of this chat not on the page yet (earlier pages), and every question asked in it
let   olderCount = Math.max(0, (window.CHAT_TOTAL || 0) - (messageList?.querySelectorAll(".chat-msg").length ?? 0));
let   chatPrompts = [];
try { chatPrompts = JSON.parse(document.getElementById("chat-prompts")?.textContent || "[]"); } catch { /* none */ }

function updateMsgCount() {
    if (!msgCountBadge || !msgCountText) return;
    const n = (messageList?.querySelectorAll(".chat-msg").length ?? 0) + olderCount;
    if (n === 0) { msgCountBadge.classList.add("hidden"); return; }
    msgCountText.textContent = _tn(n, "{n} message", "{n} messages");
    msgCountBadge.classList.remove("hidden");
}

function buildMsgNav() {
    if (!msgNavDropdown) return;
    msgNavDropdown.innerHTML = "";
    const userMsgs = messageList?.querySelectorAll(".chat-msg:has(.user-bubble)") ?? [];
    // Questions from earlier pages that aren't loaded yet: picking one loads pages until it's there
    const notLoaded = chatPrompts.filter((p) => !document.getElementById(`user-msg-${currentChatId}-${p.id}`));
    notLoaded.forEach((p) => {
        const btn  = document.createElement("button");
        btn.className   = "msg-nav-item";
        btn.textContent = p.text.length > 55 ? p.text.slice(0, 55) + "…" : p.text;
        btn.setAttribute("role", "menuitem");
        btn.addEventListener("click", async () => {
            closeMsgNav();
            const id = `user-msg-${currentChatId}-${p.id}`;
            while (!document.getElementById(id) && document.getElementById("older-messages")) {
                if (!(await loadOlderMessages())) break;
            }
            // Straight there: a smooth scroll would pass (and load photos for) every recipe on the way
            document.getElementById(id)?.scrollIntoView({ behavior: "instant", block: "center" });
        });
        msgNavDropdown.appendChild(btn);
    });
    if (!userMsgs.length && !notLoaded.length) {
        const empty = document.createElement("p");
        empty.className = "msg-nav-empty";
        empty.textContent = _t("No messages yet");
        msgNavDropdown.appendChild(empty);
        return;
    }
    userMsgs.forEach((wrapper) => {
        const text = wrapper.querySelector(".user-bubble")?.textContent?.trim() ?? "";
        const btn  = document.createElement("button");
        btn.className   = "msg-nav-item";
        btn.textContent = text.length > 55 ? text.slice(0, 55) + "…" : text;
        btn.setAttribute("role", "menuitem");
        btn.addEventListener("click", () => {
            wrapper.scrollIntoView({ behavior: "smooth", block: "center" });
            closeMsgNav();
        });
        msgNavDropdown.appendChild(btn);
    });
}

function closeMsgNav() {
    msgNavDropdown?.classList.add("hidden");
    msgCountBadge?.setAttribute("aria-expanded", "false");
}

msgCountBadge?.addEventListener("click", (e) => {
    e.stopPropagation();
    const isOpen = !msgNavDropdown?.classList.contains("hidden");
    if (isOpen) { closeMsgNav(); return; }
    buildMsgNav();
    // Render off-screen to measure real width before positioning
    msgNavDropdown.style.left = "-9999px";
    msgNavDropdown.style.top  = "-9999px";
    msgNavDropdown.style.transform = "none";
    msgNavDropdown.classList.remove("hidden");
    const dropW   = msgNavDropdown.offsetWidth;
    const rect    = msgCountBadge.getBoundingClientRect();
    const centerX = rect.left + rect.width / 2;
    const left    = Math.max(8, Math.min(window.innerWidth - dropW - 8, centerX - dropW / 2));
    msgNavDropdown.style.top  = `${rect.bottom + 6}px`;
    msgNavDropdown.style.left = `${left}px`;
    msgCountBadge.setAttribute("aria-expanded", "true");
});

document.addEventListener("click", (e) => {
    if (!document.getElementById("msg-nav-container")?.contains(e.target)) closeMsgNav();
});

function updateHeaderTitle(title) {
    if (!titleDisplay) return;
    titleDisplay.textContent = title || "";
    if (titleWrap) titleWrap.classList.toggle("invisible", !title);
}

function startTitleEdit() {
    if (!titleInput || !titleDisplay) return;
    titleInput.value = titleDisplay.textContent.trim();
    titleDisplay.classList.add("hidden");
    titlePencil?.classList.add("hidden");
    titleInput.classList.remove("hidden");
    titleInput.focus();
    titleInput.select();
}

async function commitTitleEdit() {
    const newTitle = titleInput.value.trim();
    const oldTitle = titleDisplay.textContent.trim();
    titleInput.classList.add("hidden");
    titleDisplay.classList.remove("hidden");
    titlePencil?.classList.remove("hidden");
    if (!newTitle || newTitle === oldTitle || !currentChatId) return;
    titleDisplay.textContent = newTitle;
    // Sync sidebar link if present
    const sidebarLink = document.querySelector(`.chat-menu-btn[data-chat-id="${currentChatId}"]`);
    if (sidebarLink) {
        sidebarLink.dataset.chatTitle = newTitle;
        const a = sidebarLink.closest(".chat-item")?.querySelector("a");
        if (a) a.textContent = newTitle;
    }
    await fetch("/chat/api/rename-chat/", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRFToken": getCsrfToken() },
        body: JSON.stringify({ chat_id: currentChatId, title: newTitle }),
    }).catch(console.error);
}

titleDisplay?.addEventListener("click", startTitleEdit);
titlePencil?.addEventListener("click",  startTitleEdit);
titleInput?.addEventListener("blur",    commitTitleEdit);
titleInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter")  { e.preventDefault(); titleInput.blur(); }
    if (e.key === "Escape") { titleInput.value = titleDisplay.textContent; titleInput.blur(); }
});
// ────────────────────────────────────────────────────────────────────────────

function addChatToSidebar(chatId, title) {
    const historyEl = document.getElementById("sidebar-history");
    if (!historyEl) return;

    const empty = document.getElementById("sidebar-empty");
    if (empty) empty.style.display = "none";

    historyEl.querySelectorAll(".chat-item").forEach((item) => {
        item.classList.remove("bg-zinc-800/60");
        const a = item.querySelector("a");
        if (a) a.className = "flex-1 min-w-0 px-3 py-2 text-xs truncate transition-colors text-zinc-500 group-hover:text-zinc-200";
    });

    const dotsSvg = `<svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor">
        <circle cx="12" cy="5" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="12" cy="19" r="1.5"/>
    </svg>`;

    const item = document.createElement("div");
    item.className = "chat-item group relative flex items-center rounded-md bg-zinc-800/60 hover:bg-zinc-800/80 transition-colors";
    item.innerHTML =
        `<a href="/chat/${chatId}/" class="flex-1 min-w-0 px-3 py-2 text-xs truncate transition-colors text-zinc-200">${title}</a>` +
        `<button class="chat-menu-btn shrink-0 opacity-0 group-hover:opacity-100 focus:opacity-100 p-1.5 mr-1 rounded text-zinc-500 hover:text-zinc-200 hover:bg-zinc-700 transition-opacity"
                 data-chat-id="${chatId}" data-chat-title="${title}" title="${escHtml(_t("Options"))}">${dotsSvg}</button>`;

    let todayList = document.getElementById("sidebar-list-today");
    if (!todayList) {
        const section = document.createElement("div");
        section.id = "sidebar-section-today";
        section.innerHTML =
            `<p class="text-zinc-600 text-[10px] font-semibold uppercase tracking-widest px-2 pb-1 pt-1">${_t("Today")}</p>` +
            '<div id="sidebar-list-today" class="space-y-0.5"></div>';
        historyEl.prepend(section);
        todayList = document.getElementById("sidebar-list-today");
    }

    todayList.prepend(item);
}

const META_ICONS = {
    "Prep":         `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>`,
    "Cook":         `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/></svg>`,
    "Serves":       `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="4"/><path d="M20 21a8 8 0 1 0-16 0"/></svg>`,
    "Difficulty":   `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>`,
    "Pantry match": `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="m5 11 4-7"/><path d="m19 11-4-7"/><path d="M2 11h20"/><path d="m3.5 11 1.6 7.4a2 2 0 0 0 2 1.6h9.8a2 2 0 0 0 2-1.6l1.7-7.4"/><path d="m9 11 1 9"/><path d="M4.5 15.5h15"/><path d="m15 11-1 9"/></svg>`,
    "Missing":      `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="9" cy="21" r="1"/><circle cx="20" cy="21" r="1"/><path d="M1 1h4l2.68 13.39a2 2 0 0 0 2 1.61h9.72a2 2 0 0 0 2-1.61L23 6H6"/></svg>`,
};

function styleRecipeMeta(p) {
    if (p.querySelector(".recipe-meta-item") || p.querySelector(".recipe-meta-chip")) return;
    const segments = p.textContent.trim().split(/[|·\n]/).map(s => s.trim()).filter(Boolean);
    const items = [];
    segments.forEach(seg => {
        const colon = seg.indexOf(":");
        if (colon === -1) return;
        const key = seg.slice(0, colon).trim();
        const val = seg.slice(colon + 1).trim();
        const icon = META_ICONS[key];
        if (!icon) return;
        if (key === "Pantry match") items.push(`<div class="recipe-meta-sep"></div>`);
        const diffClass = key === "Difficulty" ? ` recipe-meta-item--${val.toLowerCase()}` : "";
        items.push(`<div class="recipe-meta-item${diffClass}">
            <span class="recipe-meta-item-icon">${icon}</span>
            <span class="recipe-meta-item-val">${escHtml(val)}</span>
            <span class="recipe-meta-item-key">${escHtml(key)}</span>
        </div>`);
    });
    if (items.length) {
        const div = document.createElement("div");
        div.className = p.className;
        div.innerHTML = items.join("");
        p.replaceWith(div);
    }
}

function parseFraction(str) {
    const UNICODE_FRACS = {
        "¼": 0.25, "½": 0.5, "¾": 0.75,
        "⅓": 1/3,  "⅔": 2/3,
        "⅛": 0.125,"⅜": 0.375,"⅝": 0.625,"⅞": 0.875,
    };
    str = str.trim();
    if (UNICODE_FRACS[str]) return UNICODE_FRACS[str];
    const wholeUnicode = str.match(/^(\d+)\s*([¼½¾⅓⅔⅛⅜⅝⅞])$/);
    if (wholeUnicode) return parseInt(wholeUnicode[1]) + UNICODE_FRACS[wholeUnicode[2]];
    const mixed = str.match(/^(\d+)\s+(\d+)\/(\d+)$/);
    if (mixed) return parseInt(mixed[1]) + parseInt(mixed[2]) / parseInt(mixed[3]);
    const simple = str.match(/^(\d+)\/(\d+)$/);
    if (simple) return parseInt(simple[1]) / parseInt(simple[2]);
    return parseFloat(str.replace(",", "."));
}

function formatQuantity(num) {
    const FRACS = [[1/8,"⅛"],[1/4,"¼"],[1/3,"⅓"],[1/2,"½"],[2/3,"⅔"],[3/4,"¾"]];
    if (num < 10) {
        const whole = Math.floor(num);
        const frac  = num - whole;
        for (const [val, sym] of FRACS) {
            if (Math.abs(frac - val) < 0.07) {
                return whole > 0 ? `${whole} ${sym}` : sym;
            }
        }
    }
    if (num >= 100) return Math.round(num).toString();
    if (Number.isInteger(num)) return num.toString();
    return parseFloat(num.toFixed(1)).toString();
}

function convertQtyUnit(qty, unitRaw, direction) {
    const unit = unitRaw.toLowerCase().trim();
    const num  = parseFraction(qty);

    if (direction === "metric") {
        const rule = IMP_TO_MET[unit];
        if (!rule) return { qty, unit: unitRaw, changed: false };
        const converted = num * rule.factor;
        return { qty: formatQuantity(converted), unit: rule.to, changed: true };
    }

    if (unit === "ml") {
        const mlNum = num;
        if (mlNum >= 960) {
            return { qty: formatQuantity(mlNum / 240), unit: "cups", changed: true };
        } else if (mlNum >= 15) {
            const tbsp = mlNum / 15;
            if (Number.isInteger(tbsp) || Math.abs(tbsp - Math.round(tbsp)) < 0.1) {
                return { qty: formatQuantity(tbsp), unit: "tbsp", changed: true };
            }
            return { qty: formatQuantity(mlNum / 5), unit: "tsp", changed: true };
        } else {
            return { qty: formatQuantity(mlNum / 5), unit: "tsp", changed: true };
        }
    }
    if (unit === "g") {
        if (num >= 454) return { qty: formatQuantity(num / 454), unit: "lb", changed: true };
        return { qty: formatQuantity(num / 28), unit: "oz", changed: true };
    }
    if (unit === "kg") {
        return { qty: formatQuantity(num * 2.205), unit: "lb", changed: true };
    }
    return { qty, unit: unitRaw, changed: false };
}

function _detectDefaultPref(ingTable) {
    let metricCount = 0, imperialCount = 0;
    ingTable.querySelectorAll("tr.ing-row").forEach((tr) => {
        if (!tr.dataset.origUnit) return;
        const u = tr.dataset.origUnit.toLowerCase().trim();
        if (IMP_TO_MET[u]) imperialCount++;
        else if (["ml","g","kg","l","liter","litre","liters","litres"].includes(u)) metricCount++;
    });
    return imperialCount >= metricCount ? "imperial" : "metric";
}

function _applyUnitPref(ingTable, toggleWrap, pref) {
    toggleWrap.querySelectorAll(".unit-toggle-btn").forEach((btn) => {
        btn.classList.toggle("is-active", btn.dataset.unit === pref);
    });
    ingredientState(ingTable).pref = pref;
    renderIngredientQuantities(ingTable);
}

// ── Ingredient quantities: unit system + servings scale ──
// Per-table state lives in memory (not data-* attributes) so it never leaks into saved HTML
const _ingredientStates = new WeakMap();
function ingredientState(ingTable) {
    if (!_ingredientStates.has(ingTable)) _ingredientStates.set(ingTable, { pref: null, scale: 1 });
    return _ingredientStates.get(ingTable);
}

// Leading amount of a quantity cell: "2", "1/2", "1 1/2", "1½", "0.5", "½", optionally a range "2-3"
const QTY_NUM = String.raw`(?:\d+\s+\d+\/\d+|\d+\/\d+|\d+\s*[¼½¾⅓⅔⅛⅜⅝⅞]|\d*[.,]?\d+|[¼½¾⅓⅔⅛⅜⅝⅞])`;
const QTY_LEAD_RE = new RegExp(`^(${QTY_NUM})(?:\\s*[-–]\\s*(${QTY_NUM}))?`);

function displayQuantity(tr, pref, scale) {
    const original = tr.dataset.origText;
    // Rows the unit toggle parsed: scale the amount, then express it in the chosen unit system
    if (tr.dataset.origUnit) {
        const amount = String(parseFraction(tr.dataset.origQty) * scale);
        if (pref && tr.dataset.unitChanged === "1") {
            const converted = convertQtyUnit(amount, tr.dataset.origUnit, pref);
            if (converted.changed) return `${converted.qty} ${converted.unit}${tr.dataset.origSuffix}`;
        }
        if (scale === 1) return original;
        return `${formatQuantity(parseFloat(amount))} ${tr.dataset.origUnit}${tr.dataset.origSuffix}`;
    }
    // Unit-less amounts ("2" eggs, "1-2" chillies); "to taste" / "a pinch" stay as they are
    if (scale === 1) return original;
    const m = original.match(QTY_LEAD_RE);
    if (!m) return original;
    const scaled = (s) => formatQuantity(parseFraction(s) * scale);
    return (m[2] ? `${scaled(m[1])}–${scaled(m[2])}` : scaled(m[1])) + original.slice(m[0].length);
}

function renderIngredientQuantities(ingTable) {
    const { pref, scale } = ingredientState(ingTable);
    ingTable.querySelectorAll("tr.ing-row").forEach((tr) => {
        const qtyCell = tr.querySelector(".ing-qty");
        if (qtyCell && tr.dataset.origText !== undefined) qtyCell.textContent = displayQuantity(tr, pref, scale);
    });
}

// "− 2 servings +" control: rescales the ingredient amounts and the Serves chip
const MAX_SERVINGS = 50;
const _scaledTables = new WeakSet();

function injectServingsScaler(bubble) {
    bubble.querySelectorAll(".ing-table-wrap").forEach((wrap) => {
        const ingTable = wrap.querySelector(".ing-table");
        if (!ingTable || _scaledTables.has(ingTable)) return;
        const scope = wrap.closest(".recipe-block") || wrap.closest(".bot-bubble") || bubble;
        const servesVal = [...scope.querySelectorAll(".recipe-meta-item")]
            .find((item) => labelKey(item.querySelector(".recipe-meta-item-key")).toLowerCase() === "serves")
            ?.querySelector(".recipe-meta-item-val");
        if (!servesVal) return;
        servesVal.dataset.baseServes ??= servesVal.textContent.trim();
        const base = parseInt(servesVal.dataset.baseServes, 10);
        if (!base) return;
        _scaledTables.add(ingTable);

        // Remember every row's original text so scaling always starts from the recipe's amounts
        ingTable.querySelectorAll("tr.ing-row").forEach((tr) => {
            const qtyCell = tr.querySelector(".ing-qty");
            if (qtyCell && tr.dataset.origText === undefined) tr.dataset.origText = qtyCell.textContent.trim();
        });

        const scaler = document.createElement("div");
        scaler.className = "servings-scaler";
        scaler.setAttribute("role", "group");
        scaler.setAttribute("aria-label", _t("Servings"));
        scaler.innerHTML = `<button type="button" class="servings-btn" data-step="-1" aria-label="${_t("Fewer servings")}">−</button>
            <span class="servings-val" aria-live="polite">${base}</span><span class="servings-label">${base === 1 ? _t("serving") : _t("servings")}</span>
            <button type="button" class="servings-btn" data-step="1" aria-label="${_t("More servings")}">+</button>`;

        let servings = base;
        const update = () => {
            ingredientState(ingTable).scale = servings / base;
            renderIngredientQuantities(ingTable);
            scaler.querySelector(".servings-val").textContent = servings;
            scaler.querySelector(".servings-label").textContent = servings === 1 ? _t("serving") : _t("servings");
            scaler.querySelector('[data-step="-1"]').disabled = servings <= 1;
            scaler.querySelector('[data-step="1"]').disabled = servings >= MAX_SERVINGS;
            scaler.classList.toggle("is-scaled", servings !== base);
            servesVal.textContent = servings === base ? servesVal.dataset.baseServes : String(servings);
            servesVal.classList.toggle("is-scaled", servings !== base);
            scope.dispatchEvent(new CustomEvent("servings-change"));   // nutrition "Whole recipe" totals follow
        };
        scaler.addEventListener("click", (e) => {
            const btn = e.target.closest(".servings-btn");
            if (!btn) return;
            servings = Math.min(MAX_SERVINGS, Math.max(1, servings + Number(btn.dataset.step)));
            update();
        });
        update();
        wrap.insertAdjacentElement("beforebegin", scaler);
    });
}

function injectUnitToggle(bubble) {
    if (bubble.dataset.unitToggleInit) return;

    let ingTable = null;
    bubble.querySelectorAll("h2").forEach((h2) => {
        if (h2.textContent.includes("🧂")) {
            let el = h2.nextElementSibling;
            while (el && !el.classList?.contains("ing-table-wrap")) el = el.nextElementSibling;
            if (el?.classList?.contains("ing-table-wrap")) ingTable = el.querySelector(".ing-table");
        }
    });
    if (!ingTable) { bubble.dataset.unitToggleInit = "1"; return; }

    let hasImperial = false, hasMetric = false;

    ingTable.querySelectorAll("tr.ing-row").forEach((tr) => {
        const qtyCell = tr.querySelector(".ing-qty");
        if (!qtyCell) return;

        const rawText = qtyCell.textContent.trim();
        const match   = rawText.match(QTY_UNIT_RE);
        if (!match) return;

        const origQty  = match[1];
        const origUnit = match[2];
        const unitLow  = origUnit.toLowerCase().trim();

        const isImperial = !!IMP_TO_MET[unitLow];
        const isMetric   = ["ml", "g", "kg", "l", "liter", "litre", "liters", "litres"].includes(unitLow);

        if (isImperial) hasImperial = true;
        if (isMetric)   hasMetric   = true;

        const metricResult   = convertQtyUnit(origQty, origUnit, "metric");
        const imperialResult = convertQtyUnit(origQty, origUnit, "imperial");

        const suffix = rawText.slice(match[0].length);

        tr.dataset.origText     = rawText;
        tr.dataset.origQty      = origQty;
        tr.dataset.origUnit     = origUnit;
        tr.dataset.origSuffix   = suffix;
        tr.dataset.metricQty    = metricResult.qty;
        tr.dataset.metricUnit   = metricResult.unit;
        tr.dataset.imperialQty  = imperialResult.qty;
        tr.dataset.imperialUnit = imperialResult.unit;
        tr.dataset.unitChanged  = metricResult.changed || imperialResult.changed ? "1" : "0";
    });

    if (!hasImperial && !hasMetric) {
        bubble.dataset.unitToggleInit = "1";
        return;
    }

    const toggleWrap = document.createElement("div");
    toggleWrap.className = "unit-toggle-wrap";

    const metricBtn = document.createElement("button");
    metricBtn.type = "button";
    metricBtn.className = "unit-toggle-btn";
    metricBtn.dataset.unit = "metric";
    metricBtn.textContent = _t("Metric");

    const imperialBtn = document.createElement("button");
    imperialBtn.type = "button";
    imperialBtn.className = "unit-toggle-btn";
    imperialBtn.dataset.unit = "imperial";
    imperialBtn.textContent = _t("Imperial");

    toggleWrap.appendChild(metricBtn);
    toggleWrap.appendChild(imperialBtn);

    ingTable.closest(".ing-table-wrap").insertAdjacentElement("beforebegin", toggleWrap);

    const pref = localStorage.getItem(UNIT_TOGGLE_KEY) || _detectDefaultPref(ingTable);
    _applyUnitPref(ingTable, toggleWrap, pref);

    toggleWrap.addEventListener("click", (e) => {
        const btn = e.target.closest(".unit-toggle-btn");
        if (!btn) return;
        const chosen = btn.dataset.unit;
        localStorage.setItem(UNIT_TOGGLE_KEY, chosen);
        _applyUnitPref(ingTable, toggleWrap, chosen);
    });

    bubble.dataset.unitToggleInit = "1";
}

// ── HTML helpers ────────────────────────────────────────────────────────────
function escHtml(str) {
    return String(str ?? "")
        .replace(/&/g, "&amp;").replace(/</g, "&lt;")
        .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function parseMarkdownLink(str) {
    return String(str ?? "").replace(/\[([^\]]+)\]\(([^)]+)\)/g,
        (_, text, url) => `<a href="${url.replace(/"/g, "&quot;")}" target="_blank" rel="noopener noreferrer">${escHtml(text)}</a>`
    );
}

// ── JSON rendering pipeline ──────────────────────────────────────────────────
function parseJsonSafe(text) {
    // Strip markdown code fences the LLM occasionally wraps around JSON
    const clean = text.trim().replace(/^```(?:json)?\s*/i, "").replace(/\s*```$/, "");
    return JSON.parse(clean);
}

async function renderFromJson(bubble, data) {
    switch (data.mode) {
        case "recipe":    buildRecipeHtml(bubble, data);    break;
        case "pantry":    buildPantryHtml(bubble, data);    break;
        case "meal_plan": buildMealPlanHtml(bubble, data);  break;
        case "followup":  buildFollowupHtml(bubble, data);  break;
        case "off_topic": buildOffTopicHtml(bubble, data);  break;
        default:
            bubble.innerHTML = `<p class="text-sm text-gray-500">${escHtml(JSON.stringify(data, null, 2))}</p>`;
            applyRecipeStyles(bubble);
    }
}

function _h2(icon, label) {
    return `<h2><span class="h2-icon">${icon}</span><span class="h2-label">${label}</span></h2>`;
}

// "Imported from example.com ↗" on recipes imported from a link
function _sourceLine(data) {
    let url;
    try { url = new URL(data.source_url); } catch { return ""; }
    if (!["http:", "https:"].includes(url.protocol)) return "";
    const name = data.source_name || url.hostname.replace(/^www\./, "");
    return `<p class="recipe-source">🔗 ${escHtml(_t("Imported from"))} <a href="${escHtml(url.href)}" target="_blank" rel="noopener nofollow">${escHtml(name)}</a></p>`;
}

// AI-tagged allergen keys, kept in the saved HTML for the allergen row (see injectAllergenInfo)
function _allergenComment(keys) {
    if (!Array.isArray(keys)) return "";
    return `<!-- allergens: ${keys.filter((k) => /^[a-z_]+$/.test(k)).join(",")} -->`;
}

function _buildNutritionTable(n) {
    if (!n) return "";
    const cols = [["Calories", n.kcal], ["Protein", n.protein], ["Carbs", n.carbs], ["Fat", n.fat]];
    // Newer recipes also carry fiber / sugar / sodium
    [["Fiber", n.fiber], ["Sugar", n.sugar], ["Sodium", n.sodium]].forEach((c) => { if (c[1]) cols.push(c); });
    return `${_h2("📊", "Nutrition")}
        <table>
            <thead><tr>${cols.map(([k]) => `<th>${k}</th>`).join("")}</tr></thead>
            <tbody><tr>${cols.map(([, v]) => `<td>${escHtml(v || "—")}</td>`).join("")}</tr></tbody>
        </table>`;
}

const CHECK_SVG   = `<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>`;
const CROSS_SVG   = `<svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>`;

function _buildIngredients(ingredients, pantryMode) {
    const statusHeader = pantryMode ? `<th class="ing-th ing-th-status"></th>` : "";
    const rows = (ingredients || []).map(ing => {
        const nameHtml = parseMarkdownLink(ing.name || "");
        const prepHtml = ing.prep ? `<em>${escHtml(ing.prep)}</em>` : "";
        let statusCell = "", rowClass = "ing-row";
        if (pantryMode) {
            if (ing.has === true) {
                statusCell = `<td class="ing-td ing-status ing-has">${CHECK_SVG}</td>`;
            } else {
                statusCell = `<td class="ing-td ing-status ing-missing-icon">${CROSS_SVG}</td>`;
                rowClass  += " ing-missing";
            }
        }
        return `<tr class="${rowClass}">
            ${statusCell}
            <td class="ing-td ing-qty">${escHtml(ing.qty || "")}</td>
            <td class="ing-td ing-name">${nameHtml}</td>
            <td class="ing-td ing-prep">${prepHtml}</td>
        </tr>`;
    }).join("\n");

    return `<div class="ing-table-wrap"><table class="ing-table">
        <thead><tr>${statusHeader}
            <th class="ing-th ing-th-qty">Qty</th>
            <th class="ing-th ing-th-name">Ingredient</th>
            <th class="ing-th ing-th-prep">Prep</th>
        </tr></thead>
        <tbody>${rows}</tbody>
    </table></div>`;
}

function _renderMultipleRecipes(bubble, recipes, renderFn) {
    bubble.innerHTML = "";
    recipes.forEach((recipe, i) => {
        if (i > 0) {
            const hr = document.createElement("hr");
            hr.className = "recipe-divider";
            bubble.appendChild(hr);
        }
        const block = document.createElement("div");
        block.className = "recipe-block";
        bubble.appendChild(block);
        renderFn(block, recipe);
    });
}

function buildRecipeHtml(bubble, data) {
    if (data.recipes?.length) {
        _renderMultipleRecipes(bubble, data.recipes, buildRecipeHtml);
        return;
    }
    const meta = data.meta || {};
    const parts = [];
    if (meta.prep)       parts.push(`Prep: ${escHtml(meta.prep)}`);
    if (meta.cook)       parts.push(`Cook: ${escHtml(meta.cook)}`);
    if (meta.serves)     parts.push(`Serves: ${escHtml(String(meta.serves))}`);
    if (meta.difficulty) parts.push(`Difficulty: ${escHtml(meta.difficulty)}`);

    const tipsHtml = (data.tips || []).map(t => `<li>${escHtml(t)}</li>`).join("");

    bubble.innerHTML = [
        data.wiki_slug ? `<!-- wiki: ${data.wiki_slug} -->`  : "",
        data.country   ? `<!-- country: ${data.country} -->` : "",
        _allergenComment(data.allergens),
        `<h1>🍽️ ${escHtml(data.title || "")}</h1>`,
        parts.length ? `<p>${parts.join(" · ")}</p>` : "",
        data.description ? `<p>${escHtml(data.description)}</p>` : "",
        _sourceLine(data),
        `${_h2("🧂", "Ingredients")}${_buildIngredients(data.ingredients, false)}`,
        `${_h2("👨‍🍳", "Instructions")}<ol>${(data.steps || []).map(s => `<li>${escHtml(s)}</li>`).join("")}</ol>`,
        `<button class="cook-now-btn" type="button">🍳 Cook Now<span class="cook-now-extra">— Step by Step</span></button>`,
        tipsHtml ? `${_h2("💡", "Tips")}<ul>${tipsHtml}</ul>` : "",
        _buildNutritionTable(data.nutrition),
    ].filter(Boolean).join("\n");

    applyRecipeStyles(bubble);
}

function buildPantryHtml(bubble, data) {
    if (data.recipes?.length) {
        _renderMultipleRecipes(bubble, data.recipes, buildPantryHtml);
        bubble.classList.add("pantry-bubble");
        return;
    }
    const meta = data.meta || {};
    const parts = [];
    if (meta.prep)         parts.push(`Prep: ${escHtml(meta.prep)}`);
    if (meta.cook)         parts.push(`Cook: ${escHtml(meta.cook)}`);
    if (meta.serves)       parts.push(`Serves: ${escHtml(String(meta.serves))}`);
    if (meta.difficulty)   parts.push(`Difficulty: ${escHtml(meta.difficulty)}`);
    if (data.pantry_match) parts.push(`Pantry match: ${escHtml(data.pantry_match)}`);

    const tipsHtml    = (data.tips || []).map(t => `<li>${escHtml(t)}</li>`).join("");
    const missingHtml = (data.missing || []).map(m =>
        `<li><strong>${escHtml(m.item)}</strong> — ${escHtml(m.substitute)}</li>`
    ).join("");

    bubble.innerHTML = [
        data.wiki_slug ? `<!-- wiki: ${data.wiki_slug} -->`  : "",
        data.country   ? `<!-- country: ${data.country} -->` : "",
        _allergenComment(data.allergens),
        `<h1>🧺 ${escHtml(data.title || "")}</h1>`,
        parts.length ? `<p>${parts.join(" · ")}</p>` : "",
        data.description ? `<p>${escHtml(data.description)}</p>` : "",
        `${_h2("🧂", "Ingredients")}${_buildIngredients(data.ingredients, true)}`,
        missingHtml ? `${_h2("🛒", "Shopping needed")}<ul>${missingHtml}</ul>` : "",
        `${_h2("👨‍🍳", "Instructions")}<ol>${(data.steps || []).map(s => `<li>${escHtml(s)}</li>`).join("")}</ol>`,
        `<button class="cook-now-btn" type="button">🍳 Cook Now<span class="cook-now-extra">— Step by Step</span></button>`,
        tipsHtml ? `${_h2("💡", "Tips")}<ul>${tipsHtml}</ul>` : "",
        _buildNutritionTable(data.nutrition),
    ].filter(Boolean).join("\n");

    applyRecipeStyles(bubble);
}

// Meal columns of a plan, in order (keys match the JSON from the meal-plan prompt)
const MEAL_PLAN_MEALS = ["breakfast", "lunch", "dinner", "snack"];
const MEAL_PLAN_LABELS = { breakfast: "Breakfast", lunch: "Lunch", dinner: "Dinner", snack: "Snack" };
const WEEKDAYS_EN = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

// "Monday" → the weekday in the interface language (plans keep English names so the calendar feed can read them)
function localWeekday(english) {
    const i = WEEKDAYS_EN.findIndex((d) => d.toLowerCase() === String(english || "").trim().toLowerCase());
    if (i < 0) return english;
    try {
        const lang = document.documentElement.lang || "en";
        return new Intl.DateTimeFormat(lang, { weekday: "long" }).format(new Date(2024, 0, 7 + i));   // 7 Jan 2024 was a Sunday
    } catch { return english; }
}

const kcalText = (n) => `~${(Math.round(n / 10) * 10).toLocaleString(document.documentElement.lang || "en")} kcal`;   // estimates: nearest 10

function buildMealPlanHtml(bubble, data) {
    const days = (data.days || []).filter((d) => d && typeof d === "object");
    const meals = MEAL_PLAN_MEALS.filter((m) => days.some((d) => d[m]));
    const num = (v) => (Number.isFinite(+v) && +v > 0 ? +v : 0);

    const mealCell = (meal, key) => {
        if (!meal) return `<td data-meal="${key}">—</td>`;
        const name = escHtml(meal.name || "");
        const meta = [
            num(meal.time) ? `⏱ ${escHtml(_t("{n} min", { n: num(meal.time) }))}` : "",
            num(meal.kcal) ? `🔥 ${kcalText(num(meal.kcal))}` : "",
        ].filter(Boolean).join(" · ");
        return `<td data-meal="${key}">
            <button class="meal-plan-recipe-btn" data-recipe="${name}" title="${escHtml(_t("Generate recipe for {name}", { name: meal.name || "" }))}">${name}</button>
            ${meal.note ? `<br><small>${escHtml(meal.note)}</small>` : ""}
            ${meta ? `<span class="mp-meta">${meta}</span>` : ""}
        </td>`;
    };

    const dayTotals = days.map((d) => meals.reduce((sum, m) => sum + num(d[m]?.kcal), 0));
    const headRow = `<th data-meal="day">Day</th>` + meals.map((m) => `<th data-meal="${m}">${MEAL_PLAN_LABELS[m]}</th>`).join("");
    const bodyRows = days.map((day, i) =>
        `<tr><td class="mp-day"><strong data-weekday="${escHtml(day.day || "")}">${escHtml(day.day || "")}</strong>` +
        (dayTotals[i] ? `<span class="mp-day-kcal">${kcalText(dayTotals[i])}</span>` : "") + `</td>` +
        meals.map((m) => mealCell(day[m], m)).join("") + `</tr>`
    ).join("\n");

    const counted = dayTotals.filter(Boolean);
    const avg = counted.length ? counted.reduce((a, b) => a + b, 0) / counted.length : 0;
    const prep = (Array.isArray(data.prep) ? data.prep : []).map((t) => String(t || "").trim()).filter(Boolean).slice(0, 5);

    bubble.innerHTML = [
        `<h1>🗓️ ${escHtml(data.title || "Meal Plan")}</h1>`,
        data.subtitle ? `<p>${escHtml(data.subtitle)}</p>` : "",
        avg ? `<p class="mp-summary">${escHtml(_t("About {kcal} a day", { kcal: kcalText(avg) }))}</p>` : "",
        `<table><thead><tr>${headRow}</tr></thead><tbody>${bodyRows}</tbody></table>`,
        prep.length ? `<h2>🥡 Prep ahead</h2><ul class="mp-prep">${prep.map((t) => `<li>${escHtml(t)}</li>`).join("")}</ul>` : "",
    ].filter(Boolean).join("\n");

    applyRecipeStyles(bubble);
}

function buildFollowupHtml(bubble, data) {
    bubble.innerHTML = [
        `<div class="followup-answer-wrap">
            <span class="followup-badge">💬 Follow-up</span>
            <div class="followup-answer-body">${marked.parse(data.answer || "")}</div>
        </div>`,
    ].filter(Boolean).join("\n");
    applyRecipeStyles(bubble);
}

function buildOffTopicHtml(bubble, data) {
    const msg = escHtml(data.message || _t("I can only help with recipes. What would you like to cook?"));
    const suggestions = [
        { flag: "🇮🇳", name: "Chicken Tikka Masala" },
        { flag: "🇯🇵", name: "Miso Ramen" },
        { flag: "🇮🇹", name: "Pasta Carbonara" },
        { flag: "🇹🇭", name: "Pad Thai" },
        { flag: "🇲🇽", name: "Tacos al Pastor" },
        { flag: "🇬🇷", name: "Moussaka" },
    ];
    const suggBtns = suggestions.map(s =>
        `<button type="button" class="off-topic-recipe-btn" data-recipe="${escHtml(s.name)}">${s.flag} ${escHtml(s.name)}</button>`
    ).join("");
    bubble.innerHTML = `
        <div class="off-topic-card">
            <div class="off-topic-header">
                <span class="off-topic-icon">🍳</span>
                <div class="off-topic-body">
                    <p class="off-topic-msg">${msg}</p>
                    <p class="off-topic-hint">${escHtml(_t("Here are some ideas to get you started:"))}</p>
                </div>
            </div>
            <div class="off-topic-section">
                <p class="off-topic-section-label">✨ ${escHtml(_t("Try a recipe"))}</p>
                <div class="off-topic-suggestions">${suggBtns}</div>
            </div>
            <div class="off-topic-section">
                <p class="off-topic-section-label">🔀 ${escHtml(_t("Or explore a mode"))}</p>
                <div class="off-topic-modes">
                    <button type="button" class="off-topic-mode-btn off-topic-mode-pantry" data-mode="pantry">
                        <span class="off-topic-mode-icon">🧺</span>
                        <span class="off-topic-mode-text">
                            <span class="off-topic-mode-title">${escHtml(_t("Pantry mode"))}</span>
                            <span class="off-topic-mode-desc">${escHtml(_t("Cook with what you have"))}</span>
                        </span>
                        <span class="off-topic-mode-arrow">→</span>
                    </button>
                    <button type="button" class="off-topic-mode-btn off-topic-mode-mealplan" data-mode="meal_plan">
                        <span class="off-topic-mode-icon">🗓️</span>
                        <span class="off-topic-mode-text">
                            <span class="off-topic-mode-title">${escHtml(_t("Meal plan"))}</span>
                            <span class="off-topic-mode-desc">${escHtml(_t("Plan your week's meals"))}</span>
                        </span>
                        <span class="off-topic-mode-arrow">→</span>
                    </button>
                </div>
            </div>
        </div>`;
}
// ─────────────────────────────────────────────────────────────────────────────

// Recipe labels (headings, table heads, meta keys, nutrition names…) are written in English and shown
// in the interface language. The English stays in data-i18n, so saved replies follow a later switch
// and code that looks for a label ("serves") can still find it.
const I18N_LABELS = ".h2-label, .ing-th, .recipe-meta-item-key, .nutrition-label, .nutrition-extra-label, " +
    ".nutrition-split-title, .cook-now-btn, .cook-now-extra, .allergen-contains-label, .recipe-videos-title, " +
    ".recipe-videos-subtitle, .recipe-video-watch-pill, .followup-badge, .unit-toggle-btn, .nutrition-view-toggle [data-view='serving'], " +
    ".recipe-meta-item[class*='recipe-meta-item--'] .recipe-meta-item-val, .nutrition-note, .nutrition-dv, " +
    ".nutrition-split-legend > span:not(.nutrition-split-title), .servings-label, h2:not(:has(.h2-label)), .meal-plan-table thead th";
// The labels above, listed so `manage.py ui_strings` / ui/tests.py collect them for translation
const RECIPE_LABELS = [_t("Ingredients"), _t("Instructions"), _t("Tips"), _t("Nutrition"), _t("Shopping needed"),
    _t("Qty"), _t("Ingredient"), _t("Prep"), _t("Cook"), _t("Serves"), _t("Difficulty"), _t("Pantry match"), _t("Missing"),
    _t("Easy"), _t("Medium"), _t("Hard"), _t("Calories"), _t("Protein"), _t("Carbs"), _t("Fat"), _t("Fiber"), _t("Sugar"),
    _t("Sodium"), _t("Cook Now"), _t("Step by Step"), _t("Follow-up"), _t("Contains"), _t("Calories from"), _t("Per serving"),
    _t("Watch"), _t("Watch & Learn"), _t("Hand-picked video tutorials"), _t("Metric"), _t("Imperial"), _t("serving"), _t("servings"),
    _t("Meal Plan"), _t("Meal plan"), _t("Day"), _t("Breakfast"), _t("Lunch"), _t("Dinner"), _t("Snack"), _t("Prep ahead")];
function localizeLabels(root) {
    root.querySelectorAll(I18N_LABELS).forEach((el) => {
        const node = [...el.childNodes].find((n) => n.nodeType === Node.TEXT_NODE && /\p{L}/u.test(n.textContent));
        if (!node) return;
        const m = node.textContent.match(/^([^\p{L}]*)(.*?)(\s*)$/su);
        if (!m) return;
        const key = el.dataset.i18n || m[2];
        el.dataset.i18n = key;
        // "Protein 10%" (calorie split) and "18% DV" keep their number
        const pct = key.match(/^(.+?) (\d+%)$/u);
        const dv = key.match(/^(\d+)% DV$/);
        node.textContent = m[1] + (dv ? _t("{n}% DV", { n: dv[1] }) : pct ? `${_t(pct[1])} ${pct[2]}` : _t(key)) + m[3];
    });
}

// English label of a recipe label element (see localizeLabels)
const labelKey = (el) => (el?.dataset.i18n || el?.textContent || "").trim();

function applyRecipeStyles(bubble) {
    const metaKeyNames = Object.keys(META_ICONS); // ["Prep","Cook","Serves","Difficulty","Pantry match","Missing"]
    bubble.querySelectorAll("p").forEach((p) => {
        const txt = p.textContent;
        if (metaKeyNames.some(k => txt.includes(k + ":"))) {
            p.classList.add("recipe-meta");
            styleRecipeMeta(p);
        }
    });
    injectCountryBadge(bubble);
    injectUnitToggle(bubble);
    injectServingsScaler(bubble);
    injectIngredientToolbar(bubble);
    injectAllergenInfo(bubble);
    placeCookNowButtons(bubble);
    stylePantryIngredients(bubble);
    styleNutritionTable(bubble);
    styleMealPlanTable(bubble);
    injectMealPlanListButton(bubble);   // needs the .meal-plan-scroll wrapper from styleMealPlanTable
    injectSaveButtons(bubble);
    animateInstructions(bubble);
    if (bubble.dataset.saved) observeRecipeMedia(bubble);   // photos + videos once it scrolls into view
    else injectRecipeImage(bubble);
    localizeLabels(bubble);
    window._localizeRegions?.(bubble);
}

// Saved replies fetch their photos and videos only when they come near the screen, so opening
// a long chat doesn't look up media for every recipe in it.
const recipeMediaObserver = "IntersectionObserver" in window
    ? new IntersectionObserver((entries) => {
        entries.forEach((entry) => {
            if (!entry.isIntersecting) return;
            recipeMediaObserver.unobserve(entry.target);
            loadRecipeMedia(entry.target);
        });
    }, { root: document.getElementById("message-list"), rootMargin: "400px 0px" })
    : null;

function observeRecipeMedia(bubble) {
    if (bubble.dataset.mediaWatched) return;
    bubble.dataset.mediaWatched = "1";
    if (recipeMediaObserver) recipeMediaObserver.observe(bubble);
    else loadRecipeMedia(bubble);
}

function loadRecipeMedia(bubble) {
    injectRecipeImage(bubble);
    const blocks = bubble.querySelectorAll(".recipe-block");
    if (blocks.length) blocks.forEach((b) => injectYouTubeVideos(b, { quiet: true }));
    else injectYouTubeVideos(bubble, { quiet: true });
}

// Videos per dish for this tab, so reopening a saved chat shows them straight away
const VIDEO_CACHE_PREFIX = "yt-videos:";
function cachedVideos(dish) {
    try { return JSON.parse(sessionStorage.getItem(VIDEO_CACHE_PREFIX + dish)); } catch { return null; }
}
function cacheVideos(dish, videos) {
    try { sessionStorage.setItem(VIDEO_CACHE_PREFIX + dish, JSON.stringify(videos)); } catch { /* storage full or unavailable */ }
}

// quiet: no skeleton (saved messages on page load: the videos just appear when they arrive)
async function injectYouTubeVideos(bubble, { quiet = false } = {}) {
    if (bubble.dataset.ytState || bubble.querySelector(".recipe-videos")) return;
    if (bubble.classList.contains("meal-plan-bubble")) return;
    bubble.dataset.ytState = "loading";

    const dishName = (bubble.querySelector("h1")?.textContent ?? "")
        .replace(/\p{Emoji}/gu, "").trim();
    if (!dishName) { delete bubble.dataset.ytState; return; }

    // Skeleton where the videos will go, replaced (or removed) once YouTube answers
    const skeleton = document.createElement("div");
    skeleton.className = "recipe-videos recipe-videos-skel";
    skeleton.setAttribute("role", "status");
    skeleton.setAttribute("aria-label", _t("Finding video tutorials"));
    skeleton.innerHTML =
        `<div class="rv-skel-head"><span class="skel skel-circle"></span>` +
        `<span style="flex:1;display:flex;flex-direction:column;gap:.4rem"><span class="skel skel-line" style="width:7rem"></span><span class="skel skel-line" style="width:10rem;height:.5rem"></span></span></div>` +
        `<div class="recipe-videos-grid">` +
        `<div class="rv-skel-card"><span class="skel rv-skel-thumb"></span><span class="skel skel-line" style="width:90%"></span><span class="skel skel-line" style="width:55%"></span></div>`.repeat(3) +
        `</div>`;
    const cached = cachedVideos(dishName);
    if (!quiet && !cached) bubble.appendChild(skeleton);

    try {
        let data = cached ? { videos: cached } : null;
        if (!data) {
            const res = await fetch(`/chat/api/youtube-videos/?q=${encodeURIComponent(dishName)}`);
            data = await res.json();
            if (res.ok && Array.isArray(data.videos)) cacheVideos(dishName, data.videos);
        }
        skeleton.remove();
        if (!data.videos?.length || !bubble.isConnected) return;

        const section = document.createElement("div");
        section.className = "recipe-videos";

        section.innerHTML = `
            <div class="recipe-videos-header">
                <div class="recipe-videos-icon-wrap">
                    <svg viewBox="0 0 24 24" fill="currentColor" width="14" height="14"><path d="M23.498 6.186a3.016 3.016 0 0 0-2.122-2.136C19.505 3.545 12 3.545 12 3.545s-7.505 0-9.377.505A3.017 3.017 0 0 0 .502 6.186C0 8.07 0 12 0 12s0 3.93.502 5.814a3.016 3.016 0 0 0 2.122 2.136c1.871.505 9.376.505 9.376.505s7.505 0 9.377-.505a3.015 3.015 0 0 0 2.122-2.136C24 15.93 24 12 24 12s0-3.93-.502-5.814zM9.545 15.568V8.432L15.818 12l-6.273 3.568z"/></svg>
                </div>
                <div class="recipe-videos-text">
                    <p class="recipe-videos-title">${escHtml(_t("Watch & Learn"))}</p>
                    <p class="recipe-videos-subtitle">${escHtml(_t("Hand-picked video tutorials"))}</p>
                </div>
            </div>
        `;

        const grid = document.createElement("div");
        grid.className = "recipe-videos-grid";

        data.videos.forEach((v, idx) => {
            const initial = (v.channel?.[0] ?? "Y").toUpperCase();
            const total   = data.videos.length;
            const card = document.createElement("div");
            card.className = "recipe-video-card";
            card.innerHTML =
                `<div class="recipe-video-thumb" data-vid="${v.id}">` +
                    `<img src="${v.thumbnail}" alt="${v.title}" loading="lazy" class="recipe-video-img">` +
                    `<div class="recipe-video-overlay"></div>` +
                    `<div class="recipe-video-play">` +
                        `<span class="recipe-video-play-btn"><svg viewBox="0 0 24 24" fill="currentColor" width="20" height="20"><path d="M8 5v14l11-7z"/></svg></span>` +
                    `</div>` +
                    `<span class="recipe-video-badge">${idx + 1}/${total}</span>` +
                    `<span class="recipe-video-watch-pill"><svg viewBox="0 0 24 24" fill="currentColor" width="10" height="10"><path d="M8 5v14l11-7z"/></svg>${_t("Watch")}</span>` +
                `</div>` +
                `<div class="recipe-video-info">` +
                    `<p class="recipe-video-title">${v.title}</p>` +
                    `<div class="recipe-video-meta">` +
                        `<span class="recipe-video-avatar">${initial}</span>` +
                        `<span class="recipe-video-channel">${v.channel}</span>` +
                        `<span class="recipe-video-yt-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="currentColor" width="13" height="13"><path d="M23.498 6.186a3.016 3.016 0 0 0-2.122-2.136C19.505 3.545 12 3.545 12 3.545s-7.505 0-9.377.505A3.017 3.017 0 0 0 .502 6.186C0 8.07 0 12 0 12s0 3.93.502 5.814a3.016 3.016 0 0 0 2.122 2.136c1.871.505 9.376.505 9.376.505s7.505 0 9.377-.505a3.015 3.015 0 0 0 2.122-2.136C24 15.93 24 12 24 12s0-3.93-.502-5.814zM9.545 15.568V8.432L15.818 12l-6.273 3.568z"/></svg></span>` +
                    `</div>` +
                `</div>`;
            grid.appendChild(card);
        });

        section.appendChild(grid);
        bubble.appendChild(section);
    } catch {
        skeleton.remove();
        // silently skip if API unavailable or key not set
    } finally {
        delete bubble.dataset.ytState;
    }
}

function injectCountryBadge(bubble) {
    if (bubble.querySelector(".recipe-country-badge")) return;
    const match = bubble.innerHTML.match(/<!--\s*country:\s*(.+?)\s*-->/);
    if (!match) return;
    const h1 = bubble.querySelector("h1");
    if (!h1) return;
    const badge = document.createElement("div");
    badge.className = "recipe-country-badge";
    badge.textContent = match[1].trim();
    const region = window._regionFromFlag?.(badge.textContent);
    if (region) badge.dataset.region = region;
    h1.insertAdjacentElement("afterend", badge);
}

function styleMealPlanTable(bubble) {
    const h1 = bubble.querySelector("h1");
    const txt = h1 ? h1.textContent.toLowerCase() : "";
    const isMealPlan = txt.includes("🗓") || txt.includes("meal plan") || txt.includes("-day meal");
    if (!isMealPlan) return;
    bubble.classList.add("meal-plan-bubble");
    // Meal plans no longer have Tips / Stock up sections; drop them from replies saved before that
    bubble.querySelectorAll("h2").forEach((h2) => {
        if (!h2.textContent.includes("💡") && !h2.textContent.includes("🛒")) return;
        if (h2.nextElementSibling?.tagName === "UL") h2.nextElementSibling.remove();
        h2.remove();
    });
    const table = bubble.querySelector(".meal-plan-table") || bubble.querySelector("table");
    if (!table) return;
    // Label each cell with its column so phones can stack the table into one card per day
    // (translated here: this runs before localizeLabels turns the headers themselves into the interface language)
    const headers = [...table.querySelectorAll("thead th")].map((th) => _t(labelKey(th)));
    table.querySelectorAll("tbody tr").forEach((tr) => {
        [...tr.children].forEach((td, i) => { if (headers[i]) td.dataset.label = headers[i]; });
        // Day names: English in the saved plan, shown in the interface language
        const dayEl = tr.children[0]?.querySelector("[data-weekday]") || tr.children[0]?.querySelector("strong");
        if (dayEl) {
            dayEl.dataset.weekday ||= dayEl.textContent.trim();
            dayEl.textContent = localWeekday(dayEl.dataset.weekday);
        }
    });
    if (bubble.querySelector(".meal-plan-scroll")) return;
    table.classList.add("meal-plan-table");
    const wrapper = document.createElement("div");
    wrapper.className = "meal-plan-scroll";
    table.parentNode.insertBefore(wrapper, table);
    wrapper.appendChild(table);
}

// ── Floating step tooltip ──
const TOOLTIP_MODE_COLORS = {
    "Pantry":    { bg: "#16a34a", text: "#fff" },
    "Meal Plan": { bg: "#7c3aed", text: "#fff" },
    "Recipe":    { bg: "var(--color-brand-500)", text: "#fff" },
};
const TOOLTIP_MODE_COLORS_DARK = {
    "Pantry":    { bg: "#15803d", text: "#d1fae5" },
    "Meal Plan": { bg: "#6d28d9", text: "#ede9fe" },
    "Recipe":    { bg: "var(--color-brand-700)", text: "var(--color-brand-100)" },
};

function _tooltipModeFromBubble(li) {
    const bubble = li.closest(".bot-bubble");
    if (!bubble) return "Recipe";
    if (bubble.classList.contains("pantry-bubble"))    return "Pantry";
    if (bubble.classList.contains("meal-plan-bubble")) return "Meal Plan";
    return "Recipe";
}

let _stepTooltipEl = null;
function showStepTooltip(e) {
    if (e.currentTarget.dataset.expanded === "1") return;
    if (!_stepTooltipEl) {
        _stepTooltipEl = document.createElement("div");
        _stepTooltipEl.className = "step-tooltip";
        _stepTooltipEl.textContent = _t("Tap for tips");
        document.body.appendChild(_stepTooltipEl);
    }
    const isDark  = document.documentElement.getAttribute("data-theme") === "dark";
    const mode    = _tooltipModeFromBubble(e.currentTarget);
    const palette = (isDark ? TOOLTIP_MODE_COLORS_DARK : TOOLTIP_MODE_COLORS)[mode];
    _stepTooltipEl.style.background = palette.bg;
    _stepTooltipEl.style.color      = palette.text;

    const r = e.currentTarget.getBoundingClientRect();
    _stepTooltipEl.style.top  = (r.top - 28) + "px";
    _stepTooltipEl.style.left = (r.left + r.width / 2 - _stepTooltipEl.offsetWidth / 2) + "px";
    _stepTooltipEl.classList.add("visible");
}
function hideStepTooltip() {
    _stepTooltipEl?.classList.remove("visible");
}

function animateInstructions(bubble) {
    if (bubble.dataset.instructionsAnimated) return;
    bubble.querySelectorAll("h2").forEach(h2 => {
        if (h2.textContent.includes("👨") || h2.textContent.toLowerCase().includes("instruction")) {
            let el = h2.nextElementSibling;
            while (el && el.tagName !== "OL") el = el.nextElementSibling;
            if (!el) return;
            const recipeName = bubble.querySelector("h1")?.textContent.replace(/\p{Emoji}/gu, "").trim() ?? "";
            el.querySelectorAll("li").forEach((li, i) => {
                li.style.animationDelay = `${i * 0.09}s`;
                li.classList.add("instruction-expandable");
                if (!bubble.dataset.saved) li.classList.add("instruction-step-animated");
                // Store plain step text before we append any children
                li.dataset.stepText = li.textContent.trim();
                li.addEventListener("click", () => expandStep(li, recipeName));
                li.addEventListener("mouseenter", showStepTooltip);
                li.addEventListener("mouseleave", hideStepTooltip);
            });
        }
    });
    bubble.dataset.instructionsAnimated = "1";
}

async function expandStep(li, recipeName) {
    if (li.dataset.loading === "1") return;

    if (li.dataset.expanded === "1") {
        const detail = li.querySelector(".step-detail");
        if (detail) {
            detail.classList.add("step-detail-collapsing");
            setTimeout(() => { detail.remove(); }, 250);
        }
        li.dataset.expanded = "0";
        li.classList.remove("step-expanded");
        return;
    }

    // Already fetched — just re-show from cache
    if (li.dataset.detailText) {
        renderStepDetail(li, li.dataset.detailText);
        return;
    }

    // First fetch — show loader
    li.dataset.loading = "1";
    li.classList.add("step-loading");

    const loader = document.createElement("div");
    loader.className = "step-loader step-skel";
    loader.setAttribute("role", "status");
    loader.setAttribute("aria-label", _t("Getting cooking tips"));
    loader.innerHTML = `
        <span class="skel skel-circle"></span>
        <span class="step-skel-lines">
            <span class="skel skel-line" style="width:96%"></span>
            <span class="skel skel-line" style="width:88%"></span>
            <span class="skel skel-line" style="width:54%"></span>
        </span>
    `;
    li.appendChild(loader);

    const stepText = (li.dataset.stepText || li.childNodes[0]?.textContent || li.textContent).trim();

    try {
        const res = await fetch("/chat/api/step-detail/", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRFToken": getCsrfToken() },
            // Same caps as the server (MAX_STEP_CHARS / MAX_RECIPE_TITLE_CHARS)
            body: JSON.stringify({ recipe: (recipeName || "").slice(0, 200), step: stepText.slice(0, 1000) }),
        });
        const data = await res.json();
        loader.remove();
        if (data.detail) {
            li.dataset.detailText = data.detail;
            renderStepDetail(li, data.detail);
        } else {
            li.querySelector(".step-hint")?.classList.remove("hidden");
            if (data.signin) window.openSigninModal?.();
        }
    } catch (_) {
        loader.remove();
        li.querySelector(".step-hint")?.classList.remove("hidden");
    }

    li.dataset.loading = "0";
    li.classList.remove("step-loading");
}

function renderStepDetail(li, text) {
    const div = document.createElement("div");
    div.className = "step-detail";
    div.innerHTML = `
        <div class="step-detail-icon">💡</div>
        <p class="step-detail-text">${text}</p>
    `;
    li.appendChild(div);
    li.dataset.expanded = "1";
    li.classList.add("step-expanded");
}

// ── Allergen & diet warnings ─────────────────────────────────────────────────
// Rules and the viewer's profile come from authentication/diet.py (json_script "diet-config").
// A recipe's allergens = what the AI tagged + keyword matches on the ingredient names.
const DIET_CONFIG = (() => {
    try { return JSON.parse(document.getElementById("diet-config")?.textContent || "null"); }
    catch { return null; }
})();
const _dietRuleCache = new Map();

function _dietKeywordPattern(kw) {
    const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const stem = /[^aeiou]y$/.test(kw) ? esc(kw.slice(0, -1)) + "(?:y|ies)" : esc(kw) + "(?:e?s)?";
    return new RegExp(`(?<!\\p{L})${stem}(?!\\p{L})`, "iu");
}

// Keyword of `rule` ({keywords, ignore}) found in text, or null
function matchDietRule(rule, text) {
    if (!rule) return null;
    if (!_dietRuleCache.has(rule)) {
        _dietRuleCache.set(rule, {
            patterns: rule.keywords.map((kw) => [kw, _dietKeywordPattern(kw)]),
            ignore: rule.ignore.map((s) => s.toLowerCase()),
        });
    }
    const { patterns, ignore } = _dietRuleCache.get(rule);
    let t = ` ${text.toLowerCase()} `;
    ignore.forEach((phrase) => { t = t.split(phrase).join(" "); });
    const hit = patterns.find(([, re]) => re.test(t));
    return hit ? hit[0] : null;
}

function _listText(items) {
    const shown = items.slice(0, 4);
    const more = items.length - shown.length;
    return shown.join(", ") + (more > 0 ? " " + _t("+{n} more", { n: more }) : "");
}

function _allergenAlert(level, icon, strong, rest) {
    const el = document.createElement("div");
    el.className = `allergen-alert allergen-alert--${level}`;
    if (level === "allergy") el.setAttribute("role", "alert");
    el.innerHTML = `<span class="allergen-alert-icon" aria-hidden="true"></span><p><strong></strong><span></span></p>`;
    el.querySelector(".allergen-alert-icon").textContent = icon;
    el.querySelector("strong").textContent = strong;
    el.querySelector("span:last-child").textContent = rest;
    return el;
}

function injectAllergenInfo(bubble) {
    if (!DIET_CONFIG) return;
    const blocks = bubble.querySelectorAll(".recipe-block");
    (blocks.length ? [...blocks] : [bubble]).forEach((scope) => {
        if (scope.querySelector(":scope > .allergen-info")) return;
        const table = scope.querySelector(".ing-table");
        if (!table) return;
        const rows = [...table.querySelectorAll("tr.ing-row")].map((tr) => ({ tr, name: tr.querySelector(".ing-name")?.textContent.trim() || "" }));

        // key → rows that contain it ([] when only the AI tagged it)
        const found = new Map();
        const comment = [...scope.childNodes].find((n) => n.nodeType === Node.COMMENT_NODE && /^\s*allergens:/.test(n.textContent));
        (comment?.textContent.replace(/^\s*allergens:/, "").split(",") || [])
            .map((k) => k.trim()).filter((k) => DIET_CONFIG.allergens[k]).forEach((k) => found.set(k, []));
        rows.forEach((r) => Object.entries(DIET_CONFIG.allergens).forEach(([key, rule]) => {
            if (!matchDietRule(rule, r.name)) return;
            if (!found.has(key)) found.set(key, []);
            found.get(key).push(r);
        }));

        // Personal warnings; a row keeps its most serious flag (allergy > diet > avoid)
        const profile = DIET_CONFIG.profile;
        const rank = { avoid: 1, diet: 2, allergy: 3 };
        const flags = new Map();
        const flag = (r, level, label) => {
            const cur = flags.get(r.tr);
            if (!cur || rank[level] > rank[cur.level]) flags.set(r.tr, { level, labels: new Set([label]) });
            else if (cur.level === level) cur.labels.add(label);
        };
        const alerts = [];

        const mine = (profile?.allergies || []).filter((k) => found.has(k));
        if (mine.length) {
            mine.forEach((k) => found.get(k).forEach((r) => flag(r, "allergy", DIET_CONFIG.allergens[k].label)));
            const labels = mine.map((k) => DIET_CONFIG.allergens[k].label.toLowerCase());
            const located = mine.some((k) => found.get(k).length);
            alerts.push(_allergenAlert("allergy", "⚠️", _t("Contains {items}", { items: _listText(labels) }),
                " " + (located ? _t("— on your allergy list. Check the highlighted ingredients before cooking.") : _t("— on your allergy list. Check the ingredients and product labels before cooking."))));
        }
        (profile?.diets || []).forEach((d) => {
            const rule = DIET_CONFIG.diets[d];
            if (!rule) return;
            const items = new Set();
            rule.allergens.forEach((k) => {
                if (!found.has(k)) return;
                if (!found.get(k).length) items.add(DIET_CONFIG.allergens[k].label.toLowerCase());
                found.get(k).forEach((r) => { items.add(r.name); flag(r, "diet", _t("Not {diet}", { diet: rule.label.toLowerCase() })); });
            });
            rule.groups.forEach((g) => rows.forEach((r) => {
                if (!matchDietRule(DIET_CONFIG.groups[g], r.name)) return;
                items.add(r.name);
                flag(r, "diet", _t("Not {diet}", { diet: rule.label.toLowerCase() }));
            }));
            if (items.size) alerts.push(_allergenAlert("diet", "🥗", _t("Not {diet}", { diet: rule.label.toLowerCase() }) + ": ", _listText([...items])));
        });
        const avoided = new Set();
        (profile?.avoid || []).forEach((term) => {
            const re = _dietKeywordPattern(term.toLowerCase());
            rows.forEach((r) => {
                if (!re.test(r.name)) return;
                avoided.add(term);
                flag(r, "avoid", _t("You avoid this"));
            });
        });
        if (avoided.size) alerts.push(_allergenAlert("avoid", "🚫", _t("Includes {items}", { items: _listText([...avoided]) }), " " + _t("— on your avoid list.")));

        flags.forEach(({ level, labels }, tr) => {
            tr.classList.add(`ing-row--${level}`);
            const nameTd = tr.querySelector(".ing-name");
            if (nameTd) nameTd.dataset.flag = `${level === "avoid" ? "🚫" : "⚠️"} ${[...labels].join(", ")}`;
        });

        if (!alerts.length && !found.size) return;
        const info = document.createElement("div");
        info.className = "allergen-info";
        alerts.forEach((a) => info.appendChild(a));
        if (found.size) {
            const row = document.createElement("div");
            row.className = "allergen-contains";
            row.innerHTML = `<span class="allergen-contains-label">Contains</span>`;
            Object.keys(DIET_CONFIG.allergens).filter((k) => found.has(k)).forEach((k) => {
                const chip = document.createElement("span");
                chip.className = "allergen-chip" + ((profile?.allergies || []).includes(k) ? " is-mine" : "");
                chip.textContent = `${DIET_CONFIG.allergens[k].emoji} ${DIET_CONFIG.allergens[k].label}`;
                row.appendChild(chip);
            });
            info.appendChild(row);
        }
        const ingH2 = [...scope.querySelectorAll("h2")].find((h2) => h2.textContent.includes("🧂"));
        (ingH2 || table.closest(".ing-table-wrap") || table).insertAdjacentElement("beforebegin", info);
    });
}

// Nutrition panel: macro cards, extra nutrients, % Daily Value, calorie split and a
// "Per serving / Whole recipe" switch that follows the servings scaler.
const NUTRITION_MACROS = [
    { key: "Calories", icon: "🔥", cls: "nutrition-card--cal"     },
    { key: "Protein",  icon: "💪", cls: "nutrition-card--protein"  },
    { key: "Carbs",    icon: "🌾", cls: "nutrition-card--carbs"    },
    { key: "Fat",      icon: "🥑", cls: "nutrition-card--fat"      },
];
const NUTRITION_EXTRAS = ["Fiber", "Sugar", "Sodium"];
// FDA Daily Values (2,000 kcal diet); sugar has none for total sugars
const NUTRITION_DV = { Calories: 2000, Protein: 50, Carbs: 275, Fat: 78, Fiber: 28, Sodium: 2300 };

function _nutritionNumbers(text) {
    return (String(text).match(/\d[\d,]*(?:\.\d+)?/g) || []).map((n) => parseFloat(n.replace(/,/g, "")));
}

// "~350–400" → 375; sodium given in g is converted to mg
function nutritionAmount(text, key) {
    const nums = _nutritionNumbers(text).slice(0, 2);
    if (!nums.length) return null;
    let n = nums.reduce((a, b) => a + b, 0) / nums.length;
    if (key === "Sodium" && /\bg\b/i.test(text) && !/mg/i.test(text)) n *= 1000;
    return n;
}

// Multiplies every number in "~350–400 kcal" by factor, keeping the rest of the text
function scaleNutrition(text, factor) {
    if (factor === 1) return text;
    return String(text).replace(/\d[\d,]*(?:\.\d+)?/g, (m) => {
        const v = parseFloat(m.replace(/,/g, "")) * factor;
        return (v >= 100 ? Math.round(v) : Math.round(v * 10) / 10).toLocaleString("en-US");
    });
}

function styleNutritionTable(bubble) {
    bubble.querySelectorAll("h2").forEach((h2) => {
        if (!(h2.textContent.includes("📊") || h2.textContent.toLowerCase().includes("nutrition"))) return;
        let table = h2.nextElementSibling;
        while (table && table.tagName !== "TABLE" && table.tagName !== "H2") table = table.nextElementSibling;
        if (table?.tagName !== "TABLE") return;

        const headers = [...table.querySelectorAll("thead th")].map((th) => th.textContent.trim());
        const values  = [...table.querySelectorAll("tbody td")].map((td) => td.textContent.trim());
        const valueOf = (key) => {
            const i = headers.indexOf(key);
            return i === -1 ? null : (values[i] || "—");
        };

        const panel = document.createElement("div");
        panel.className = "nutrition-panel";
        const grid = document.createElement("div");
        grid.className = "nutrition-grid";
        NUTRITION_MACROS.forEach(({ key, icon, cls }) => {
            const val = valueOf(key);
            if (val === null) return;
            const card = document.createElement("div");
            card.className = `nutrition-card ${cls}`;
            card.innerHTML = `<span class="nutrition-icon">${icon}</span><span class="nutrition-value"></span><span class="nutrition-label"></span>`;
            card.querySelector(".nutrition-value").textContent = val;
            card.querySelector(".nutrition-label").textContent = key;
            grid.appendChild(card);
        });
        if (!grid.children.length) return;
        panel.appendChild(grid);

        const extras = NUTRITION_EXTRAS.filter((key) => valueOf(key) !== null);
        if (extras.length) {
            const row = document.createElement("div");
            row.className = "nutrition-extras";
            extras.forEach((key) => {
                const chip = document.createElement("span");
                chip.className = "nutrition-extra";
                chip.innerHTML = `<span class="nutrition-extra-label"></span><strong class="nutrition-value"></strong>`;
                chip.querySelector(".nutrition-extra-label").textContent = key;
                chip.querySelector(".nutrition-value").textContent = valueOf(key);
                chip.querySelector(".nutrition-value").dataset.nutrient = key;
                row.appendChild(chip);
            });
            panel.appendChild(row);
        }
        table.replaceWith(panel);
    });

    // Finish new panels, and upgrade grids saved before panels existed
    bubble.querySelectorAll(".nutrition-grid").forEach((grid) => {
        let panel = grid.parentElement;
        if (!panel.classList.contains("nutrition-panel")) {
            panel = document.createElement("div");
            panel.className = "nutrition-panel";
            grid.replaceWith(panel);
            panel.appendChild(grid);
        }
        if (panel.dataset.ready) return;
        finishNutritionPanel(panel);
    });
    wireNutritionToggles(bubble);
}

function finishNutritionPanel(panel) {
    panel.querySelectorAll(".nutrition-card").forEach((card) => {
        const val = card.querySelector(".nutrition-value");
        if (!val) return;
        val.dataset.nutrient ??= card.querySelector(".nutrition-label")?.textContent.trim() || "";
    });
    const amounts = {};
    panel.querySelectorAll(".nutrition-value[data-nutrient]").forEach((val) => {
        const key = val.dataset.nutrient;
        val.dataset.perServing ??= val.textContent.trim();
        const n = nutritionAmount(val.dataset.perServing, key);
        if (n === null) return;
        amounts[key] = n;
        if (!NUTRITION_DV[key]) return;
        const dv = document.createElement("span");
        dv.className = "nutrition-dv";
        dv.textContent = _t("{n}% DV", { n: Math.round((n / NUTRITION_DV[key]) * 100) });
        val.closest(".nutrition-card, .nutrition-extra").appendChild(dv);
    });

    // Where the calories come from: protein 4 kcal/g, carbs 4, fat 9
    const kcal = { protein: (amounts.Protein || 0) * 4, carbs: (amounts.Carbs || 0) * 4, fat: (amounts.Fat || 0) * 9 };
    const total = kcal.protein + kcal.carbs + kcal.fat;
    if (total > 0) {
        const pct = Object.fromEntries(Object.entries(kcal).map(([k, v]) => [k, Math.round((v / total) * 100)]));
        const label = { protein: _t("Protein"), carbs: _t("Carbs"), fat: _t("Fat") };
        const split = document.createElement("div");
        split.className = "nutrition-split";
        split.setAttribute("role", "img");
        split.setAttribute("aria-label", _t("Calories from protein {p}%, carbs {c}%, fat {f}%", { p: pct.protein, c: pct.carbs, f: pct.fat }));
        split.innerHTML =
            `<div class="nutrition-split-bar">${Object.keys(kcal).map((k) => `<span class="nutrition-seg nutrition-seg--${k}" style="width:${pct[k]}%"></span>`).join("")}</div>` +
            `<div class="nutrition-split-legend"><span class="nutrition-split-title">Calories from</span>${Object.keys(kcal).map((k) => `<span><i class="nutrition-dot nutrition-seg--${k}"></i>${label[k]} ${pct[k]}%</span>`).join("")}</div>`;
        panel.appendChild(split);
    }
    const note = document.createElement("p");
    note.className = "nutrition-note";
    note.textContent = _t("AI estimate · % Daily Value per serving, based on a 2,000 kcal diet. Not medical advice.");
    panel.appendChild(note);
    panel.dataset.ready = "1";
}

// "Per serving | Whole recipe" switch (not saved; added again whenever a recipe is shown)
function wireNutritionToggles(bubble) {
    bubble.querySelectorAll(".nutrition-panel").forEach((panel) => {
        if (panel.querySelector(".nutrition-view-toggle")) return;
        const scope = panel.closest(".recipe-block") || panel.closest(".bot-bubble") || bubble;
        const servesVal = [...scope.querySelectorAll(".recipe-meta-item")]
            .find((item) => labelKey(item.querySelector(".recipe-meta-item-key")).toLowerCase() === "serves")
            ?.querySelector(".recipe-meta-item-val");
        const base = parseInt(servesVal?.dataset.baseServes ?? servesVal?.textContent, 10);
        if (!base) return;

        const toggle = document.createElement("div");
        toggle.className = "nutrition-view-toggle";
        toggle.setAttribute("role", "group");
        toggle.setAttribute("aria-label", _t("Nutrition amounts"));
        toggle.innerHTML = `<button type="button" data-view="serving">${escHtml(_t("Per serving"))}</button><button type="button" data-view="total"></button>`;
        let view = "serving";
        const render = () => {
            const servings = parseInt(servesVal.textContent, 10) || base;
            const factor = view === "total" ? servings : 1;
            panel.querySelectorAll("[data-per-serving]").forEach((el) => { el.textContent = scaleNutrition(el.dataset.perServing, factor); });
            panel.classList.toggle("is-total", view === "total");
            toggle.querySelector('[data-view="total"]').textContent = _t("Whole recipe · {n}", { n: servings });
            toggle.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.view === view)));
        };
        toggle.addEventListener("click", (e) => {
            const btn = e.target.closest("button[data-view]");
            if (!btn) return;
            view = btn.dataset.view;
            render();
        });
        scope.addEventListener("servings-change", render);
        panel.prepend(toggle);
        render();
    });
}

// Hover (or tap) the "Calories from" bar or its legend: highlights one macro and shows
// its grams, calories and share. Delegated, so it also works on saved recipes; the grams
// are read from the cards at hover time, so they follow the Per serving / Whole recipe switch.
(function () {
    const MACROS = { protein: ["Protein", 4], carbs: ["Carbs", 4], fat: ["Fat", 9] };
    let tip = null, active = null;

    const keyOf = (el) => el?.className.match(/nutrition-seg--(protein|carbs|fat)/)?.[1] || null;
    const fmt = (n) => (n >= 100 ? Math.round(n) : Math.round(n * 10) / 10).toLocaleString("en-US");

    function details(split, key) {
        const panel = split.closest(".nutrition-panel");
        const [label, perGram] = MACROS[key];
        const val = panel?.querySelector(`.nutrition-value[data-nutrient="${label}"]`);
        const grams = val ? nutritionAmount(val.textContent, label) : null;
        const pct = parseFloat(split.querySelector(`.nutrition-seg--${key}`)?.style.width) || 0;
        const scope = panel?.classList.contains("is-total") ? _t("whole recipe") : _t("per serving");
        return { label, pct, scope, grams, kcal: grams === null ? null : grams * perGram };
    }

    function hide() {
        tip?.classList.remove("visible");
        active?.classList.remove("is-hovering");
        active?.querySelectorAll(".is-active").forEach((el) => el.classList.remove("is-active"));
        active = null;
    }

    function show(split, key) {
        if (active && active !== split) hide();
        active = split;
        split.classList.add("is-hovering");
        split.querySelectorAll(".nutrition-seg, .nutrition-split-legend > span").forEach((el) => {
            el.classList.toggle("is-active", keyOf(el.matches(".nutrition-seg") ? el : el.querySelector(".nutrition-dot")) === key);
        });
        const d = details(split, key);
        if (!tip) {
            tip = document.createElement("div");
            tip.className = "nutrition-tip";
            tip.setAttribute("role", "tooltip");
            document.body.appendChild(tip);
        }
        tip.innerHTML =
            `<div class="nutrition-tip-head"><i class="nutrition-dot nutrition-seg--${key}"></i>${escHtml(_t(d.label))}<span>${escHtml(_t("{n}% of calories", { n: fmt(d.pct) }))}</span></div>` +
            (d.grams === null ? "" : `<div class="nutrition-tip-body">${fmt(d.grams)} g × ${MACROS[key][1]} kcal/g = <strong>${fmt(d.kcal)} kcal</strong> ${d.scope}</div>`);
        const seg = split.querySelector(`.nutrition-seg--${key}`);
        const r = (seg && seg.offsetWidth ? seg : split.querySelector(".nutrition-split-bar")).getBoundingClientRect();
        tip.classList.add("visible");
        const w = tip.offsetWidth, h = tip.offsetHeight;
        const left = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), window.innerWidth - w - 8);
        const above = r.top - h - 10;
        tip.style.left = left + "px";
        tip.style.top = (above > 8 ? above : r.bottom + 10) + "px";
    }

    // Which macro is under the pointer: a legend item, or the bar (with a taller hit area than its 8px).
    function keyAt(e) {
        const split = e.target.closest?.(".nutrition-split");
        if (!split) return [null, null];
        const item = e.target.closest(".nutrition-split-legend > span:not(.nutrition-split-title)");
        if (item) return [split, keyOf(item.querySelector(".nutrition-dot"))];
        const bar = split.querySelector(".nutrition-split-bar").getBoundingClientRect();
        if (e.clientY < bar.top - 10 || e.clientY > bar.bottom + 10) return [split, null];
        for (const seg of split.querySelectorAll(".nutrition-seg")) {
            const r = seg.getBoundingClientRect();
            if (r.width && e.clientX >= r.left && e.clientX <= r.right) return [split, keyOf(seg)];
        }
        return [split, null];
    }

    document.addEventListener("pointermove", (e) => {
        if (e.pointerType === "touch") return;
        const [split, key] = keyAt(e);
        if (split && key) show(split, key); else if (active) hide();
    });
    document.addEventListener("click", (e) => {
        const [split, key] = keyAt(e);
        if (split && key) {
            const same = active === split && split.querySelector(`.nutrition-seg--${key}.is-active`);
            same && e.pointerType === "touch" ? hide() : show(split, key);
        } else if (active) hide();
    });
    window.addEventListener("scroll", () => { if (active) hide(); }, true);
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && active) hide(); });
})();

function stylePantryIngredients(bubble) {
    // Status icons (✓/✗) are now built directly into the ing-table HTML;
    // only need to tag the bubble so the green theme applies.
    if (bubble.textContent.includes("Pantry match") || bubble.querySelector('[data-i18n="Pantry match"]')) bubble.classList.add("pantry-bubble");
}

function bubbleHtmlForSave(bubble) {
    const clone = bubble.cloneNode(true);
    clone.querySelectorAll(
        ".recipe-hero-placeholder, .recipe-hero-single, .recipe-image-grid, .recipe-images-section, .unit-toggle-wrap, .servings-scaler, .todoist-btn, .ing-toolbar, .meal-plan-list-btn, .save-recipe-btn, .nutrition-view-toggle"
    ).forEach(el => el.remove());
    // Allergen warnings are personal to the viewer; rebuilt whenever the recipe is shown
    clone.querySelectorAll(".allergen-info").forEach((el) => el.remove());
    clone.querySelectorAll(".ing-row--allergy, .ing-row--diet, .ing-row--avoid").forEach((tr) => tr.classList.remove("ing-row--allergy", "ing-row--diet", "ing-row--avoid"));
    clone.querySelectorAll(".ing-name[data-flag]").forEach((td) => td.removeAttribute("data-flag"));
    // Nutrition: always save per-serving amounts
    clone.querySelectorAll("[data-per-serving]").forEach((el) => { el.textContent = el.dataset.perServing; });
    clone.querySelectorAll(".nutrition-panel.is-total").forEach((el) => el.classList.remove("is-total"));
    // Servings scaler: save the recipe's own serving count, not the scaled one
    clone.querySelectorAll("[data-base-serves]").forEach((el) => {
        el.textContent = el.dataset.baseServes;
        el.classList.remove("is-scaled");
    });
    // New table format: restore qty cell to original text before saving
    clone.querySelectorAll("tr[data-orig-text]").forEach((tr) => {
        const qtyCell = tr.querySelector(".ing-qty");
        if (qtyCell) qtyCell.textContent = tr.dataset.origText;
    });
    // Old list format (backward compat for already-saved chats)
    clone.querySelectorAll("li[data-orig-text]").forEach((li) => {
        const target = li.querySelector("p") || li;
        for (const node of target.childNodes) {
            if (node.nodeType === Node.TEXT_NODE && node.textContent.trim()) {
                node.textContent = li.dataset.origText;
                break;
            }
        }
    });
    return clone.innerHTML;
}

// Photos per dish for this tab, so reopening a saved chat shows them straight away
const IMAGE_CACHE_PREFIX = "food-images:";

async function injectRecipeImage(bubble) {
    if (bubble.dataset.imgState || bubble.querySelector(".recipe-hero-img, .recipe-image-grid, .recipe-images-section")) return;
    bubble.dataset.imgState = "loading";

    // Same clean title the cookbook uses, so saved recipes can find these photos in the cache
    const label = bubble.querySelector("h1") ? recipeTitleOf(bubble) : "";
    if (!label) { delete bubble.dataset.imgState; return; }

    // Saved replies get no placeholder: the photos just appear at the top when they arrive
    const quiet = !!bubble.dataset.saved;
    const placeholder = document.createElement("div");
    placeholder.className = "recipe-hero-placeholder";
    let cached = null;
    try { cached = JSON.parse(sessionStorage.getItem(IMAGE_CACHE_PREFIX + label)); } catch { /* storage unavailable */ }
    if (!quiet && !cached) bubble.insertBefore(placeholder, bubble.firstChild);
    else bubble.insertBefore(placeholder, bubble.firstChild).hidden = true;

    try {
        let data = cached ? { images: cached } : null;
        if (!data) {
            const res = await fetch(`/chat/api/food-images/?q=${encodeURIComponent(label)}`);
            data = await res.json();
            if (res.ok && Array.isArray(data.images)) {
                try { sessionStorage.setItem(IMAGE_CACHE_PREFIX + label, JSON.stringify(data.images)); } catch { /* storage full */ }
            }
        }

        if (!placeholder.isConnected || !data.images?.length) {
            placeholder.remove();
            return;
        }

        const cameraSvg = `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/></svg>`;
        const zoomSvg   = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/><line x1="11" y1="8" x2="11" y2="14"/><line x1="8" y1="11" x2="14" y2="11"/></svg>`;

        const { images } = data;
        const section = document.createElement("div");
        section.className = "recipe-images-section";

        const grid = document.createElement("div");
        grid.className = `recipe-img-grid recipe-img-grid--${images.length}`;

        images.forEach((photo, i) => {
            const card = document.createElement("div");
            card.className = "recipe-image-card";

            const img     = document.createElement("img");
            img.src       = photo.url;
            img.alt       = photo.alt || label;
            img.className = "recipe-hero-img";
            img.loading   = "lazy";
            img.onerror   = () => card.remove();
            if (!quiet && !cached) {
                card.classList.add("is-loading");   // skeleton tile until the photo arrives
                img.onload = () => card.classList.remove("is-loading");
            }

            const overlay = document.createElement("div");
            overlay.className = "recipe-image-overlay";
            overlay.innerHTML =
                `<span class="recipe-image-card-label">${escHtml(label)}</span>` +
                `<span class="recipe-image-card-counter">${i + 1}/${images.length}</span>` +
                (photo.credit
                    ? `<a class="recipe-image-credit" href="${photo.credit.link}" target="_blank" rel="noopener noreferrer">📷 ${escHtml(photo.credit.name)}</a>`
                    : "");

            const zoomBtn = document.createElement("div");
            zoomBtn.className = "recipe-image-zoom-btn";
            zoomBtn.innerHTML = zoomSvg;

            card.appendChild(img);
            card.appendChild(overlay);
            card.appendChild(zoomBtn);
            grid.appendChild(card);
        });

        section.appendChild(grid);
        placeholder.replaceWith(section);
    } catch {
        placeholder.remove();
    } finally {
        delete bubble.dataset.imgState;
    }
}

// Move each Cook Now button into its recipe's Instructions heading (right end of the row)
function placeCookNowButtons(bubble) {
    bubble.querySelectorAll(".cook-now-btn").forEach((btn) => {
        // Older saved replies have plain text; split it so phones can show just "Cook Now"
        if (!btn.querySelector(".cook-now-extra") && btn.textContent.includes(" — ")) {
            const [main, extra] = btn.textContent.split(" — ");
            // The button is a flex row, so its gap supplies the space before the dash
            btn.innerHTML = `${escHtml(main.trim())}<span class="cook-now-extra">— ${escHtml(extra.trim())}</span>`;
        }
        if (btn.closest("h2")) return;
        const scope = btn.closest(".recipe-block") || btn.closest(".bot-bubble") || bubble;
        const heading = [...scope.querySelectorAll("h2")].find((h2) =>
            h2.textContent.includes("👨") || h2.textContent.toLowerCase().includes("instruction"));
        if (heading) heading.appendChild(btn);
    });
}

// ── Ingredient toolbar: unit toggle + shopping list / Todoist buttons ──
// Toolbar row above each ingredients table; stripped before saving so history HTML stays clean
function injectIngredientToolbar(bubble) {
    bubble.querySelectorAll(".ing-table-wrap").forEach((table) => {
        if (table.previousElementSibling?.classList.contains("ing-toolbar")) return;
        // Controls already placed right above the table: servings scaler and/or unit toggle
        const controls = [];
        let el = table.previousElementSibling;
        while (el && (el.classList.contains("servings-scaler") || el.classList.contains("unit-toggle-wrap"))) {
            controls.push(el);
            el = el.previousElementSibling;
        }
        if (!controls.length && !window.USER_AUTHENTICATED && !window.TODOIST_CONNECTED) return;
        const toolbar = document.createElement("div");
        toolbar.className = "ing-toolbar";
        const scaler = controls.find((c) => c.classList.contains("servings-scaler"));
        const toggle = controls.find((c) => c.classList.contains("unit-toggle-wrap"));
        [scaler, toggle].filter(Boolean).forEach((c) => toolbar.appendChild(c));
        const actions = document.createElement("div");
        actions.className = "ing-toolbar-actions";
        if (window.USER_AUTHENTICATED) {
            const listBtn = document.createElement("button");
            listBtn.type = "button";
            listBtn.className = "add-to-list-btn";
            listBtn.textContent = "🛒 " + _t("Add to shopping list");
            actions.appendChild(listBtn);
            const cookedBtn = document.createElement("button");
            cookedBtn.type = "button";
            cookedBtn.className = "cooked-it-btn";
            cookedBtn.title = _t("Take what this recipe used out of your pantry");
            cookedBtn.textContent = "✅ " + _t("Cooked it");
            actions.appendChild(cookedBtn);
        }
        if (window.TODOIST_CONNECTED) {
            const todoistBtn = document.createElement("button");
            todoistBtn.type = "button";
            todoistBtn.className = "todoist-btn";
            todoistBtn.textContent = _t("Send to Todoist");
            actions.appendChild(todoistBtn);
        }
        if (actions.children.length) toolbar.appendChild(actions);
        table.insertAdjacentElement("beforebegin", toolbar);
    });
}

// ── Save to cookbook ──
// Recipes already saved from this chat: { lowercase title: saved recipe id }.
// A function (hoisted) rather than a const: history bubbles are styled earlier in this file.
function savedRecipes() {
    if (!savedRecipes.map) {
        try { savedRecipes.map = JSON.parse(document.getElementById("saved-recipes-data")?.textContent || "{}"); }
        catch { savedRecipes.map = {}; }
    }
    return savedRecipes.map;
}

function recipeScopes(bubble) {
    const blocks = [...bubble.querySelectorAll(".recipe-block")];
    const scopes = blocks.length ? blocks : [bubble];
    return scopes.filter((s) => s.querySelector("h1") && s.querySelector(".ing-table-wrap"));
}

function setSaveState(btn, recipeId) {
    btn.dataset.recipeId = recipeId || "";
    btn.classList.toggle("is-saved", Boolean(recipeId));
    btn.textContent = recipeId ? "★ " + _t("Saved") : "☆ " + _t("Save");
    btn.title = recipeId ? _t("Remove from My Recipes") : _t("Save to My Recipes");
}

function injectSaveButtons(bubble) {
    if (!window.USER_AUTHENTICATED || window.COOKBOOK_PAGE) return;
    recipeScopes(bubble).forEach((scope) => {
        if (scope.querySelector(":scope > .save-recipe-btn")) return;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "save-recipe-btn";
        setSaveState(btn, savedRecipes()[recipeTitleOf(scope).toLowerCase()]);
        scope.classList.add("has-save-btn");
        scope.prepend(btn);
    });
}

// What the cookbook stores: a clean snapshot of the card plus fields for search and filters
function recipeSnapshot(scope) {
    const clone = document.createElement("div");
    clone.innerHTML = bubbleHtmlForSave(scope);
    clone.querySelectorAll(".recipe-videos").forEach((el) => el.remove());
    const meta = {};
    scope.querySelectorAll(".recipe-meta-item").forEach((item) => {
        const key = item.querySelector(".recipe-meta-item-key")?.textContent.trim().toLowerCase();
        const val = item.querySelector(".recipe-meta-item-val");
        if (key) meta[key] = val?.dataset.baseServes || val?.textContent.trim() || "";
    });
    return {
        chat_id:     currentChatId,
        title:       recipeTitleOf(scope),
        html:        clone.innerHTML,
        kind:        scope.querySelector(".ing-status") ? "pantry" : "recipe",
        country:     scope.innerHTML.match(/<!--\s*country:\s*(.+?)\s*-->/)?.[1] || "",
        prep:        meta.prep || "",
        cook:        meta.cook || "",
        servings:    meta.serves || "",
        difficulty:  meta.difficulty || "",
        ingredients: [...scope.querySelectorAll(".ing-name")].map((td) => td.textContent.trim()),
    };
}

async function toggleSaveRecipe(btn) {
    const scope = btn.parentElement;
    const title = recipeTitleOf(scope);
    const savedId = btn.dataset.recipeId;
    btn.disabled = true;
    try {
        const res = await fetch(savedId ? `/cookbook/api/${savedId}/delete/` : "/cookbook/api/save/", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRFToken": getCsrfToken() },
            body: JSON.stringify(savedId ? {} : recipeSnapshot(scope)),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || _t("Couldn't update My Recipes."));
        if (savedId) {
            delete savedRecipes()[title.toLowerCase()];
            setSaveState(btn, null);
            window.showSidebarToast?.(_t("Removed from My Recipes"));
        } else {
            savedRecipes()[title.toLowerCase()] = data.recipe.id;
            setSaveState(btn, data.recipe.id);
            window.showSidebarToast?.(_t("Saved to My Recipes"));
        }
    } catch (err) {
        window.showSidebarToast?.(err.message);
    } finally {
        btn.disabled = false;
    }
}

messageList?.addEventListener("click", (e) => {
    const btn = e.target.closest(".save-recipe-btn");
    if (btn && !btn.disabled) toggleSaveRecipe(btn);
});

// ── Meal plan → shopping list ──
// The plan only names dishes, so the server asks the LLM for one merged ingredient list
function injectMealPlanListButton(bubble) {
    if (!window.USER_AUTHENTICATED) return;
    const scroll = bubble.querySelector(".meal-plan-scroll");
    if (!scroll || scroll.nextElementSibling?.classList.contains("meal-plan-list-btn")) return;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "meal-plan-list-btn";
    btn.textContent = "🛒 " + _t("Shopping list for this plan");
    scroll.insertAdjacentElement("afterend", btn);
}

function mealPlanDays(table) {
    const headers = [...table.querySelectorAll("thead th")].map((th) => (th.dataset.meal || labelKey(th)).toLowerCase());
    return [...table.querySelectorAll("tbody tr")].map((tr) => {
        const cells = [...tr.children];
        const dayEl = cells[0]?.querySelector("[data-weekday]");
        const day = { day: dayEl?.dataset.weekday || cells[0]?.textContent.trim() || "" };
        cells.slice(1).forEach((td, i) => {
            const key = MEAL_PLAN_MEALS.find((k) => headers[i + 1]?.includes(k));
            const name = td.querySelector(".meal-plan-recipe-btn")?.dataset.recipe || td.querySelector("a, button")?.textContent.trim();
            if (key && name) day[key] = name;
        });
        return day;
    });
}

const _mealPlanItems = new WeakMap();   // button → items already fetched for that plan

async function mealPlanToShoppingList(btn) {
    const bubble = btn.closest(".bot-bubble");
    const table = bubble?.querySelector(".meal-plan-table");
    if (!table || !window.ShoppingLists) return;
    const title = recipeTitleOf(bubble);

    let items = _mealPlanItems.get(btn);
    if (!items) {
        const original = btn.textContent;
        btn.disabled = true;
        btn.classList.add("is-loading");
        btn.textContent = _t("Building shopping list…");
        try {
            const res = await fetch("/lists/api/meal-plan-items/", {
                method: "POST",
                headers: { "Content-Type": "application/json", "X-CSRFToken": getCsrfToken() },
                body: JSON.stringify({ title, days: mealPlanDays(table) }),
            });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) throw new Error(data.error || _t("Couldn't build the shopping list."));
            items = data.items;
            _mealPlanItems.set(btn, items);
        } catch (err) {
            btn.textContent = `⚠️ ${err.message}`;
            setTimeout(() => { btn.textContent = original; }, 3500);
            return;
        } finally {
            btn.disabled = false;
            btn.classList.remove("is-loading");
            if (btn.textContent === _t("Building shopping list…")) btn.textContent = original;
        }
    }
    window.ShoppingLists.openPicker(btn, { name: _t("{title} groceries", { title }), items });
}

messageList?.addEventListener("click", (e) => {
    const btn = e.target.closest(".meal-plan-list-btn");
    if (btn && !btn.disabled) mealPlanToShoppingList(btn);
});

function recipeBlockOf(btn) {
    return btn.closest(".recipe-block") || btn.closest(".bot-bubble");
}

function recipeTitleOf(block) {
    // Strip emoji plus the variation selectors / joiners that come with them (🍽️ = U+1F37D U+FE0F)
    return (block.querySelector("h1")?.textContent ?? "Recipe").replace(/[\p{Extended_Pictographic}\uFE0F\u200D]/gu, "").trim();
}

// Pantry recipes only need the missing ingredients; everything else needs all of them
function shoppingRows(block) {
    const rows = [...block.querySelectorAll(".ing-table tbody tr")];
    const missing = rows.filter((tr) => tr.classList.contains("ing-missing"));
    return missing.length ? missing : rows;
}

function shoppingListFor(block, fields = [".ing-qty", ".ing-name", ".ing-prep"]) {
    return shoppingRows(block).map((tr) =>
        fields.map((sel) => tr.querySelector(sel)?.textContent.trim()).filter(Boolean).join(" ")
    ).filter(Boolean);
}

async function sendToTodoist(btn) {
    const block = recipeBlockOf(btn);
    const title = recipeTitleOf(block);
    const items = shoppingListFor(block);
    const original = btn.textContent;
    btn.disabled = true;
    btn.textContent = _t("Sending…");
    try {
        const res = await fetch("/integrations/api/todoist/send/", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRFToken": getCsrfToken() },
            body: JSON.stringify({ title, items }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || _t("Couldn't send to Todoist."));
        btn.textContent = "✓ " + _tn(data.added, "Added {n} item to Todoist", "Added {n} items to Todoist");
    } catch (err) {
        btn.textContent = `⚠️ ${err.message}`;
    }
    setTimeout(() => { btn.textContent = original; btn.disabled = false; }, 3500);
}

messageList?.addEventListener("click", (e) => {
    const todoistBtn = e.target.closest(".todoist-btn");
    if (todoistBtn && !todoistBtn.disabled) sendToTodoist(todoistBtn);

    const cookedBtn = e.target.closest(".cooked-it-btn");
    if (cookedBtn && !cookedBtn.disabled) openPantryUse(recipeBlockOf(cookedBtn), cookedBtn);

    const listBtn = e.target.closest(".add-to-list-btn");
    if (listBtn && !listBtn.disabled && window.ShoppingLists) {
        const block = recipeBlockOf(listBtn);
        // Shopping list items: quantity + ingredient (prep notes like "diced" don't matter at the store)
        window.ShoppingLists.openPicker(listBtn, {
            name:  recipeTitleOf(block),
            items: shoppingListFor(block, [".ing-qty", ".ing-name"]),
        });
    }
});

// Counts the dish for "most-cooked dishes" on the admin dashboard (the server ignores repeats within a few hours)
function recordCooked(title, source) {
    if (!title) return;
    fetch("/cookbook/api/cooked/", {
        method: "POST",
        keepalive: true,
        headers: { "Content-Type": "application/json", "X-CSRFToken": getCsrfToken() },
        body: JSON.stringify({ title, source }),
    }).catch(() => {});
}

// ── "Cooked it": take what a recipe used out of the pantry ──
// The server matches ingredients to pantry items and works out what's left (shopping/usage.py);
// nothing changes until the user confirms here. Uses the amounts as shown, so a scaled recipe counts.
async function openPantryUse(block, btn = null) {
    if (!block || !window.USER_AUTHENTICATED) return;
    recordCooked(recipeTitleOf(block), btn ? "button" : "cook_mode");
    const ingredients = [...block.querySelectorAll("tr.ing-row")].map((tr) => ({
        qty:  tr.querySelector(".ing-qty")?.textContent.trim() || "",
        name: tr.querySelector(".ing-name")?.textContent.trim() || "",
    })).filter((i) => i.name);
    if (!ingredients.length) return;
    const toast = (msg) => window.showSidebarToast?.(msg);
    if (btn) btn.disabled = true;
    let data;
    try {
        const res = await fetch("/lists/api/pantry/use-preview/", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRFToken": getCsrfToken() },
            body: JSON.stringify({ ingredients }),
        });
        data = await res.json();
        if (!res.ok) throw new Error(data.error || _t("Couldn't check your pantry."));
    } catch (err) {
        toast(err.message === "Failed to fetch" ? _t("You're offline — this needs a connection.") : err.message);
        return;
    } finally {
        if (btn) btn.disabled = false;
    }
    if (!data.matches.length) {
        toast(_t("None of these ingredients are in your pantry"));
        return;
    }
    showPantryUsePanel(recipeTitleOf(block), data);
}

function showPantryUsePanel(title, data) {
    document.querySelector(".pantry-use-overlay")?.remove();
    // row state: what happens to each item; starts from the server's suggestion
    const rows = data.matches.map((m) => ({ ...m, apply: m.confident, removing: m.action === "remove" }));
    const overlay = document.createElement("div");
    overlay.className = "pantry-use-overlay";
    overlay.innerHTML = `
        <div class="pantry-use-panel" role="dialog" aria-modal="true" aria-labelledby="pantry-use-title">
            <div class="pantry-use-head">
                <h2 id="pantry-use-title">${escHtml(_t("Update your pantry"))}</h2>
                <p></p>
            </div>
            <ul class="pantry-use-list"></ul>
            <p class="pantry-use-note"></p>
            <div class="pantry-use-actions">
                <button type="button" class="pantry-use-cancel">${escHtml(_t("Not now"))}</button>
                <button type="button" class="pantry-use-apply"></button>
            </div>
        </div>`;
    overlay.querySelector(".pantry-use-head p").textContent = _t("What “{title}” used, from what you have.", { title });
    overlay.querySelector(".pantry-use-note").textContent =
        (data.unmatched ? _tn(data.unmatched, "{n} other ingredient wasn't in your pantry.", "{n} other ingredients weren't in your pantry.") + " " : "") +
        _t("Unticked items stay as they are.");
    const list = overlay.querySelector(".pantry-use-list");
    const applyBtn = overlay.querySelector(".pantry-use-apply");

    function render() {
        list.innerHTML = "";
        rows.forEach((row, i) => {
            const li = document.createElement("li");
            li.className = "pantry-use-row" + (row.apply ? "" : " is-off") + (row.removing ? " is-removing" : "");
            li.innerHTML = `
                <label class="pantry-use-check"><input type="checkbox" data-i="${i}"${row.apply ? " checked" : ""}><span></span></label>
                <div class="pantry-use-main">
                    <div class="pantry-use-name"></div>
                    <div class="pantry-use-used"></div>
                </div>
                <div class="pantry-use-amount">
                    <span class="pantry-use-current"></span><span class="pantry-use-arrow" aria-hidden="true">→</span>
                    ${row.removing ? `<span class="pantry-use-gone">${_t("Used up")}</span>`
                                   : `<input class="pantry-use-input" data-i="${i}" maxlength="40" placeholder="${escHtml(_t("amount"))}" aria-label="${escHtml(_t("Amount left"))}">`}
                    <button type="button" class="pantry-use-toggle" data-i="${i}">${row.removing ? _t("Keep some") : _t("Used up")}</button>
                </div>`;
            li.querySelector(".pantry-use-name").textContent = row.name;
            li.querySelector(".pantry-use-used").textContent =
                row.confident ? _t("Used {items}", { items: row.used.join(", ") }) : _t("Used {items} — couldn't work out how much is left", { items: row.used.join(", ") });
            li.querySelector(".pantry-use-current").textContent = row.current || "—";
            const input = li.querySelector(".pantry-use-input");
            if (input) input.value = row.remaining || "";
            list.appendChild(li);
        });
        const count = rows.filter((r) => r.apply).length;
        applyBtn.textContent = count ? _tn(count, "Update {n} item", "Update {n} items") : _t("Nothing to update");
        applyBtn.disabled = !count;
    }

    list.addEventListener("change", (e) => {
        const box = e.target.closest('input[type="checkbox"]');
        if (box) { rows[Number(box.dataset.i)].apply = box.checked; render(); }
    });
    list.addEventListener("input", (e) => {
        const input = e.target.closest(".pantry-use-input");
        if (!input) return;
        const row = rows[Number(input.dataset.i)];
        row.remaining = input.value;
        if (!row.apply) {   // editing an amount means "update this one"
            row.apply = true;
            input.closest(".pantry-use-row").classList.remove("is-off");
            input.closest(".pantry-use-row").querySelector('input[type="checkbox"]').checked = true;
            const count = rows.filter((r) => r.apply).length;
            applyBtn.textContent = _tn(count, "Update {n} item", "Update {n} items");
            applyBtn.disabled = false;
        }
    });
    list.addEventListener("click", (e) => {
        const toggle = e.target.closest(".pantry-use-toggle");
        if (!toggle) return;
        const row = rows[Number(toggle.dataset.i)];
        row.removing = !row.removing;
        row.apply = true;
        if (!row.removing && !row.remaining) row.remaining = row.current;
        render();
    });

    function close() {
        overlay.remove();
        document.removeEventListener("keydown", onKey);
    }
    function onKey(e) { if (e.key === "Escape") close(); }
    document.addEventListener("keydown", onKey);
    overlay.addEventListener("click", (e) => { if (e.target === overlay) close(); });
    overlay.querySelector(".pantry-use-cancel").addEventListener("click", close);

    applyBtn.addEventListener("click", async () => {
        const changes = rows.filter((r) => r.apply).map((r) => (
            r.removing || !String(r.remaining || "").trim()
                ? { id: r.id, action: "remove" }
                : { id: r.id, action: "set", quantity: String(r.remaining).trim() }
        ));
        applyBtn.disabled = true;
        applyBtn.textContent = _t("Updating…");
        try {
            const res = await fetch("/lists/api/pantry/use/", {
                method: "POST",
                headers: { "Content-Type": "application/json", "X-CSRFToken": getCsrfToken() },
                body: JSON.stringify({ changes }),
            });
            const result = await res.json();
            if (!res.ok) throw new Error(result.error || _t("Couldn't update your pantry."));
            close();
            const parts = [];
            if (result.updated) parts.push(_t("{n} updated", { n: result.updated }));
            if (result.removed) parts.push(_t("{n} used up", { n: result.removed }));
            window.showSidebarToast?.(_t("Pantry: {changes}", { changes: parts.join(", ") }));
            window.ShoppingLists?.reloadPantry?.();
        } catch (err) {
            applyBtn.disabled = false;
            render();
            window.showSidebarToast?.(err.message === "Failed to fetch" ? _t("You're offline — this needs a connection.") : err.message);
        }
    });

    render();
    document.body.appendChild(overlay);
    applyBtn.focus();
}

function showMessages() {
    if (!hasMessages) { hasMessages = true; setEmptyLayout(false); if (welcomeScreen) welcomeScreen.style.display = "none"; if (!temporaryChat) document.getElementById("share-btn")?.classList.remove("hidden"); }
    refreshTempToggle();
    const bgFloaters = document.getElementById("chat-bg-floaters");
    if (bgFloaters) bgFloaters.hidden = false;
}

// Apply to any history bubbles already in the DOM.
// First strip any stale placeholders that were accidentally persisted before this fix.
function hydrateSavedBubbles(root) {
    root.querySelectorAll(".bot-bubble .recipe-hero-placeholder").forEach(el => el.remove());
    root.querySelectorAll(".bot-bubble").forEach(bubble => {
        bubble.dataset.saved = "1";   // already on screen: no entrance animation or loading placeholders
        applyRecipeStyles(bubble);    // photos + videos load when it scrolls into view
    });
}
hydrateSavedBubbles(document);

// ── Earlier messages ────────────────────────────────────────
// A chat opens with its newest messages (CHAT_PAGE_SIZE in views.py); scrolling near the top
// loads the page before them from /chat/api/older-messages/, keeping the view where it was.
const olderBox = document.getElementById("older-messages");
let olderLoading = null;

function loadOlderMessages() {
    if (olderLoading) return olderLoading;
    if (!olderBox?.isConnected || !currentChatId) return Promise.resolve(false);
    const btn = document.getElementById("older-messages-btn");
    olderBox.classList.add("is-loading");
    if (btn) btn.textContent = _t("Loading earlier messages…");
    olderLoading = (async () => {
        try {
            const res = await fetch(`/chat/api/older-messages/?chat_id=${encodeURIComponent(currentChatId)}&before=${encodeURIComponent(olderBox.dataset.before)}`);
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            const data = await res.json();
            // Keep the first visible message where it is on screen while the older ones go in above it
            const anchor = [...messageList.querySelectorAll(".chat-msg")].find((el) => el.getBoundingClientRect().bottom > messageList.getBoundingClientRect().top);
            const anchorTop = anchor?.getBoundingClientRect().top;
            const tpl = document.createElement("template");
            tpl.innerHTML = data.html;
            const added = [...tpl.content.querySelectorAll(".chat-msg")];
            olderBox.after(tpl.content);
            added.forEach(hydrateSavedBubbles);
            if (anchor) messageList.scrollTop += anchor.getBoundingClientRect().top - anchorTop;
            olderCount = Math.max(0, olderCount - added.length);
            if (added.length) olderBox.dataset.before = added[0].dataset.msgId;
            if (!data.has_more || !added.length) { olderObserver?.disconnect(); olderBox.remove(); olderCount = 0; }
            updateMsgCount();
            return true;
        } catch (err) {
            console.error("older messages", err);
            if (btn) btn.textContent = _t("Couldn't load earlier messages. Try again");
            return false;
        } finally {
            olderBox.classList.remove("is-loading");
            if (btn && olderBox.isConnected && btn.textContent !== _t("Couldn't load earlier messages. Try again")) btn.textContent = _t("Show earlier messages");
            olderLoading = null;
        }
    })();
    return olderLoading;
}

const olderObserver = olderBox && "IntersectionObserver" in window
    ? new IntersectionObserver((entries) => {
        if (entries.some((e) => e.isIntersecting)) loadOlderMessages();
    }, { root: messageList, rootMargin: "600px 0px 0px 0px" })
    : null;
// Start watching after the page has opened at the bottom, so it doesn't fire straight away
if (olderObserver) requestAnimationFrame(() => requestAnimationFrame(() => olderBox.isConnected && olderObserver.observe(olderBox)));
document.getElementById("older-messages-btn")?.addEventListener("click", () => loadOlderMessages());

const copyIconSvg     = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="14" height="14" x="8" y="8" rx="2" ry="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/></svg>`;
const checkIconSvg    = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>`;
const downloadIconSvg = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>`;
const spinnerSvg      = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="animation:spin .8s linear infinite"><path d="M21 12a9 9 0 1 1-6.219-8.56"/></svg>`;

// PDF download
messageList?.addEventListener("click", async (e) => {
    const btn = e.target.closest(".bot-download-btn");
    if (!btn) return;
    const bubble = btn.closest(".chat-msg")?.querySelector(".bot-bubble");
    if (!bubble) return;

    const title = bubble.querySelector("h1")?.innerText?.trim() || "Recipe";

    const clone = bubble.cloneNode(true);
    clone.querySelectorAll("[class*='mt-1']").forEach((el) => el.remove());

    const originalHTML = btn.innerHTML;
    btn.innerHTML = spinnerSvg;
    btn.disabled  = true;

    try {
        const res = await fetch("/chat/api/download-pdf/", {
            method:  "POST",
            headers: { "Content-Type": "application/json", "X-CSRFToken": getCsrfToken() },
            body:    JSON.stringify({ html: clone.innerHTML, title }),
        });

        if (!res.ok) {
            const data = await res.json().catch(() => ({}));
            throw new Error(data.error || _t("Couldn't make the PDF. Try again in a moment."));
        }

        const blob     = await res.blob();
        const url      = URL.createObjectURL(blob);
        const anchor   = document.createElement("a");
        // Letters from any language stay in the name ("パニール-ラップ.pdf"); emoji and symbols go
        const filename = (title.toLowerCase().replace(/[^\p{L}\p{M}\p{N}]+/gu, "-").replace(/^-|-$/g, "").slice(0, 80) || "recipe") + ".pdf";
        anchor.href     = url;
        anchor.download = filename;
        document.body.appendChild(anchor);
        anchor.click();
        document.body.removeChild(anchor);
        URL.revokeObjectURL(url);
    } catch (err) {
        console.error("PDF download error", err);
        window.showSidebarToast?.(err.message === "Failed to fetch" ? _t("You're offline — the PDF needs a connection.") : err.message);
    } finally {
        btn.innerHTML = originalHTML;
        btn.disabled  = false;
    }
});

function appendUserMessage(content, imageUrl = null) {
    showMessages();
    const wrapper = document.createElement("div");
    wrapper.className = "chat-msg group flex justify-end items-end gap-2 px-4 md:px-6 py-3 max-w-4xl mx-auto w-full";
    wrapper.id = `user-msg-${currentChatId || "new"}-live-${++_liveMsgCounter}`;
    const copyBtn = document.createElement("button");
    copyBtn.className = "user-copy-btn opacity-0 group-hover:opacity-100 focus:opacity-100 shrink-0 p-1.5 rounded-lg transition-all";
    copyBtn.title = _t("Copy message");
    copyBtn.innerHTML = copyIconSvg;
    const bubble = document.createElement("div");
    bubble.className = "user-bubble";
    if (imageUrl) {
        const img = document.createElement("img");
        img.src = imageUrl;
        img.className = "user-msg-img";
        img.alt = _t("Uploaded image");
        bubble.appendChild(img);
    }
    const textNode = document.createElement("span");
    textNode.textContent = content;
    bubble.appendChild(textNode);
    wrapper.appendChild(copyBtn);
    wrapper.appendChild(bubble);
    messageList.appendChild(wrapper);
    messageList.scrollTo({ top: messageList.scrollHeight, behavior: "smooth" });
    updateMsgCount();
}

// User message copy — delegated
messageList?.addEventListener("click", (e) => {
    const btn = e.target.closest(".user-copy-btn");
    if (!btn) return;
    const text = btn.closest(".chat-msg")?.querySelector(".user-bubble")?.textContent ?? "";
    navigator.clipboard.writeText(text).then(() => {
        btn.innerHTML = checkIconSvg;
        btn.classList.add("copied");
        setTimeout(() => { btn.innerHTML = copyIconSvg; btn.classList.remove("copied"); }, 1500);
    }).catch(console.error);
});

function appendBotMessage() {
    showMessages();
    const wrapper = document.createElement("div");
    wrapper.className = "chat-msg group flex gap-3 md:gap-4 px-4 md:px-6 py-4 max-w-4xl mx-auto w-full";
    const avatar = document.createElement("div");
    avatar.className = "bot-avatar shrink-0 mt-0.5";
    const contentWrap = document.createElement("div");
    contentWrap.className = "flex-1 min-w-0";
    const bubble = document.createElement("div");
    bubble.className = "bot-bubble";
    const toolbar = document.createElement("div");
    toolbar.className = "mt-1.5 flex items-center gap-0.5 opacity-0 group-hover:opacity-100 transition-opacity";
    toolbar.innerHTML =
        `<button class="bot-copy-btn p-1.5 rounded-lg transition-all" title="${escHtml(_t("Copy response"))}">${copyIconSvg}</button>` +
        `<button class="bot-download-btn p-1.5 rounded-lg transition-all" title="${escHtml(_t("Download as PDF"))}">${downloadIconSvg}</button>`;
    contentWrap.appendChild(bubble);
    contentWrap.appendChild(toolbar);
    wrapper.appendChild(avatar);
    wrapper.appendChild(contentWrap);
    messageList.appendChild(wrapper);
    messageList.scrollTo({ top: messageList.scrollHeight, behavior: "smooth" });
    return bubble;
}

// Bot message copy — delegated
// Meal plan recipe button clicks — generate recipe for selected meal
messageList?.addEventListener("click", (e) => {
    const btn = e.target.closest(".meal-plan-recipe-btn");
    if (!btn || abortController) return;
    input.value = btn.dataset.recipe;
    input.dispatchEvent(new Event("input"));
    form.requestSubmit();
});

// Off-topic: recipe suggestion clicks
messageList?.addEventListener("click", (e) => {
    const btn = e.target.closest(".off-topic-recipe-btn");
    if (!btn || abortController) return;
    input.value = btn.dataset.recipe;
    input.dispatchEvent(new Event("input"));
    form.requestSubmit();
});

// Off-topic: mode button clicks
messageList?.addEventListener("click", (e) => {
    const btn = e.target.closest(".off-topic-mode-btn");
    if (!btn) return;
    if (btn.dataset.mode === "pantry") enterPantryMode();
    else if (btn.dataset.mode === "meal_plan") enterMealPlanMode();
    document.getElementById("chat-form")?.scrollIntoView({ behavior: "smooth", block: "end" });
});

// YouTube thumbnail → inline iframe
messageList?.addEventListener("click", (e) => {
    const thumb = e.target.closest(".recipe-video-thumb");
    if (!thumb) return;
    const vid = thumb.dataset.vid;
    if (!vid) return;
    const iframe = document.createElement("iframe");
    iframe.src = `https://www.youtube.com/embed/${vid}?autoplay=1`;
    iframe.className = "recipe-video-iframe";
    iframe.allow = "accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture";
    iframe.allowFullscreen = true;
    thumb.replaceWith(iframe);
});

messageList?.addEventListener("click", (e) => {
    const btn = e.target.closest(".bot-copy-btn");
    if (!btn) return;
    const text = btn.closest(".chat-msg")?.querySelector(".bot-bubble")?.innerText ?? "";
    navigator.clipboard.writeText(text).then(() => {
        btn.innerHTML = checkIconSvg;
        btn.classList.add("copied");
        setTimeout(() => { btn.innerHTML = copyIconSvg; btn.classList.remove("copied"); }, 1500);
    }).catch(console.error);
});

async function streamImageRecipe(file) {
    abortController = new AbortController();
    setStopMode(true);

    const bubble = appendBotMessage();
    bubble.classList.add("streaming");
    bubble.innerHTML = recipeSkeleton(_t("Analysing your image…"));

    let fullText    = "";
    let streamChatId = null;

    const formData = new FormData();
    formData.append("image", file);
    if (temporaryChat) formData.append("temporary", "1");
    else if (currentChatId) formData.append("chat_id", currentChatId);

    try {
        const response = await fetch("/chat/api/image-recipe/", {
            method: "POST",
            headers: { "X-CSRFToken": getCsrfToken() },
            body: formData,
            signal: abortController.signal,
        });
        if (!response.ok) { await showRequestError(bubble, response, _t("Error processing image.")); return; }

        const reader  = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";

        while (true) {
            const { value, done } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });
            const parts = buffer.split("\n\n");
            buffer = parts.pop();
            for (const part of parts) {
                if (!part.startsWith("data: ")) continue;
                try {
                    const data = JSON.parse(part.slice(6));
                    if (data.chat_id && !data.done && !data.token) {
                        streamChatId = data.chat_id;
                    } else if (data.token) {
                        fullText += data.token;
                    } else if (data.error) {
                        bubble.innerHTML = `<span class="text-red-500">⚠️ ${escHtml(data.error)}</span>`;
                    } else if (data.done) {
                        bubble.classList.remove("streaming");
                        showModelLabel(bubble, data.model);
                        noteAnonLeft(data.anon_left, bubble);
                        try {
                            await renderFromJson(bubble, parseJsonSafe(fullText));
                        } catch {
                            bubble.innerHTML = marked.parse(fullText);
                            applyRecipeStyles(bubble);
                        }
                        updateMsgCount();
                        streamChatId = data.chat_id || streamChatId;
                        if (data.chat_id && data.chat_id !== currentChatId) {
                            currentChatId = data.chat_id;
                            window.history.pushState(null, "", `/chat/${currentChatId}/`);
                            addChatToSidebar(currentChatId, data.chat_title || _t("Image Recipe"));
                            updateHeaderTitle(data.chat_title || _t("Image Recipe"));
                        }
                        if (streamChatId) {
                            await injectYouTubeVideos(bubble);
                            fetch("/chat/api/save-bot-message/", {
                                method: "POST",
                                headers: { "Content-Type": "application/json", "X-CSRFToken": getCsrfToken() },
                                body: JSON.stringify({ chat_id: streamChatId, content: bubbleHtmlForSave(bubble), markdown: fullText }),
                            }).catch(console.error);
                        }
                    }
                } catch (ex) { console.error("SSE parse error", ex); }
            }
        }
    } catch (error) {
        if (error.name !== "AbortError") {
            bubble.textContent = "⚠️ " + _t("Network error: {error}", { error: error.message });
        }
    } finally {
        bubble.classList.remove("streaming");
        setStopMode(false);
    }
}

async function streamResponse(userMessage) {
    abortController = new AbortController();
    setStopMode(true);

    const bubble = appendBotMessage();
    bubble.classList.add("streaming");
    bubble.innerHTML = recipeSkeleton(_t("Crafting your recipe…"));
    let fullText = "";
    let streamChatId = null; // received from server before first token

    try {
        const response = await fetch("/chat/api/message/", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRFToken": getCsrfToken() },
            body: JSON.stringify(temporaryChat
                ? { message: userMessage, model: selectedModel, temporary: true, history: tempHistory }
                : { message: userMessage, chat_id: currentChatId, model: selectedModel }),
            signal: abortController.signal,
        });
        if (!response.ok) { await showRequestError(bubble, response, _t("Error generating recipe.")); return; }

        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";

        while (true) {
            const { value, done } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });
            const parts = buffer.split("\n\n");
            buffer = parts.pop();
            for (const part of parts) {
                if (!part.startsWith("data: ")) continue;
                try {
                    const data = JSON.parse(part.slice(6));
                    if (data.chat_id && !data.done && !data.token) {
                        // Early chat_id event — store so we can save on abort
                        streamChatId = data.chat_id;
                    } else if (data.token) {
                        fullText += data.token;
                        // JSON accumulates silently; loading indicator stays visible
                    } else if (data.error) {
                        bubble.innerHTML = `<span class="text-red-500">⚠️ ${escHtml(data.error)}</span>`;
                    } else if (data.done) {
                        bubble.classList.remove("streaming");
                        showModelLabel(bubble, data.model);
                        noteAnonLeft(data.anon_left, bubble);
                        try {
                            await renderFromJson(bubble, parseJsonSafe(fullText));
                        } catch {
                            bubble.innerHTML = marked.parse(fullText);
                            applyRecipeStyles(bubble);
                        }
                        updateMsgCount();
                        if (temporaryChat) rememberTempTurn(userMessage, fullText);
                        streamChatId = data.chat_id || streamChatId;
                        if (data.chat_id && !currentChatId) {
                            currentChatId = data.chat_id;
                            window.history.pushState(null, "", `/chat/${currentChatId}/`);
                            addChatToSidebar(currentChatId, data.chat_title || userMessage);
                            updateHeaderTitle(data.chat_title || userMessage);
                        }
                        if (streamChatId) {
                            const ytBlocks = bubble.querySelectorAll(".recipe-block");
                            if (ytBlocks.length) {
                                await Promise.all([...ytBlocks].map(b => injectYouTubeVideos(b)));
                            } else {
                                await injectYouTubeVideos(bubble);
                            }
                            fetch("/chat/api/save-bot-message/", {
                                method: "POST",
                                headers: { "Content-Type": "application/json", "X-CSRFToken": getCsrfToken() },
                                body: JSON.stringify({ chat_id: streamChatId, content: bubbleHtmlForSave(bubble), markdown: fullText }),
                            }).catch(console.error);
                        }
                    }
                } catch (e) { console.error("SSE parse error", e); }
            }
        }
    } catch (error) {
        if (error.name === "AbortError") {
            // Update URL + sidebar for new chats aborted before done
            if (!currentChatId && streamChatId) {
                currentChatId = streamChatId;
                window.history.pushState(null, "", `/chat/${currentChatId}/`);
                addChatToSidebar(currentChatId, userMessage);
                updateHeaderTitle(userMessage);
            }
            // Try to render whatever JSON we have; fallback to a stopped message
            if (fullText.trim()) {
                try {
                    await renderFromJson(bubble, parseJsonSafe(fullText));
                } catch {
                    bubble.innerHTML = `<p class="text-sm text-gray-400">${escHtml(_t("Response was stopped before completion."))}</p>`;
                }
            }
            if (temporaryChat && fullText.trim()) rememberTempTurn(userMessage, fullText);
            const saveId = streamChatId || currentChatId;
            if (saveId && bubble.innerHTML) {
                fetch("/chat/api/save-bot-message/", {
                    method: "POST",
                    headers: { "Content-Type": "application/json", "X-CSRFToken": getCsrfToken() },
                    body: JSON.stringify({ chat_id: saveId, content: bubbleHtmlForSave(bubble), markdown: fullText }),
                }).catch(console.error);
            }
        } else {
            bubble.textContent = "⚠️ " + _t("Network error: {error}", { error: error.message });
        }
    } finally {
        bubble.classList.remove("streaming");
        setStopMode(false);
    }
}

form?.addEventListener("submit", async (e) => {
    e.preventDefault();

    // Signed out and the free message is used: sign in first (what they typed is kept)
    if (anonSigninNeeded()) {
        askToSignIn({ keepDraft: true });
        return;
    }

    // Image-to-recipe path
    if (imageActive) {
        if (!imagePendingFile || abortController) return;
        const file = imagePendingFile;
        if (window.innerWidth < 768) closeSidebar();
        // Create a fresh object URL for the user bubble (exitImageMode revokes the thumb URL)
        const previewUrl = URL.createObjectURL(file);
        appendUserMessage(_t("Recipe from image"), previewUrl);
        exitImageMode();
        try { await streamImageRecipe(file); }
        finally { input.focus(); }
        return;
    }

    const raw = input.value.trim();
    if (abortController) return;
    let userMessage;
    if (pantryActive) {
        // Saved pantry plus anything typed; the input may be empty when the pantry isn't
        const items = [...await savedPantryNames(), raw].filter(Boolean);
        if (!items.length) return;
        userMessage = pantryMessage(items, pantryUseUp, raw);
        pantryUseUp = [];
    } else if (importLinkActive) {
        if (!raw) return;
        userMessage = linkForImport(raw);
        if (!userMessage) { showImportHint(); return; }
    } else if (mealPlanActive) {
        userMessage = await mealPlanRequest(raw);   // the chips are enough; typed text is extra notes
    } else {
        if (!raw) return;
        userMessage = raw;
    }
    if (window.innerWidth < 768) closeSidebar();
    appendUserMessage(userMessage);
    input.value = "";
    input.style.height = "auto";
    exitPantryMode();
    exitMealPlanMode();
    exitImportLinkMode();
    try { await streamResponse(userMessage); }
    finally { input.focus(); }
});

// --- Plus menu (pantry / meal plan picker) ---
const plusMenuBtn      = document.getElementById("plus-menu-btn");
const plusMenuDropdown = document.getElementById("plus-menu-dropdown");

// Composer menus open upwards by default; when there isn't room above (e.g. the message box sits in the
// middle of an empty chat, or the window is short) they open on whichever side has more room, capped to fit.
function placeComposerMenu(menu, anchor) {
    if (!menu || !anchor || menu.classList.contains("hidden")) return;
    menu.classList.remove("opens-below");
    menu.style.maxHeight = "";
    const cssMax = parseFloat(getComputedStyle(menu).maxHeight) || Infinity;
    const natural = Math.min(menu.scrollHeight, cssMax);
    const a = anchor.getBoundingClientRect();
    const topLimit = (document.querySelector(".chat-header")?.getBoundingClientRect().bottom ?? 0) + 8;
    const gap = 10;
    const above = a.top - gap - topLimit;
    const below = window.innerHeight - 8 - a.bottom - gap;
    const openBelow = natural > above && below > above;
    menu.classList.toggle("opens-below", openBelow);
    menu.style.maxHeight = `${Math.max(120, Math.floor(Math.min(natural, openBelow ? below : above)))}px`;
}
window.addEventListener("resize", () => {
    placeComposerMenu(document.getElementById("plus-menu-dropdown"), document.getElementById("plus-menu-btn"));
    placeComposerMenu(document.getElementById("model-picker-menu"), document.getElementById("model-picker-btn"));
});

function closePlusMenu() {
    plusMenuDropdown?.classList.add("hidden");
    plusMenuBtn?.setAttribute("aria-expanded", "false");
    plusMenuBtn?.classList.remove("is-open");
}

plusMenuBtn?.addEventListener("click", (e) => {
    e.stopPropagation();
    const isOpen = !plusMenuDropdown?.classList.contains("hidden");
    if (isOpen) { closePlusMenu(); return; }
    plusMenuDropdown?.classList.remove("hidden");
    placeComposerMenu(plusMenuDropdown, plusMenuBtn);
    plusMenuBtn.setAttribute("aria-expanded", "true");
    plusMenuBtn.classList.add("is-open");
});

document.addEventListener("click", (e) => {
    if (!document.getElementById("plus-menu-wrap")?.contains(e.target)) closePlusMenu();
});

// Close menu when a mode is selected
document.getElementById("pantry-btn")?.addEventListener("click", closePlusMenu, { capture: true });
document.getElementById("meal-plan-btn")?.addEventListener("click", closePlusMenu, { capture: true });
document.getElementById("image-recipe-btn")?.addEventListener("click", closePlusMenu, { capture: true });

// --- Import from link mode ---
// The server imports any message containing a link; the mode makes that explicit and
// accepts links typed without https:// ("allrecipes.com/recipe/…").
const importLinkBtn    = document.getElementById("import-link-btn");
const importLinkPrefix = document.getElementById("import-link-prefix");
const IMPORT_PLACEHOLDER = _t("Paste a recipe link — a blog or a YouTube video…");

let importLinkActive = false;

function enterImportLinkMode() {
    importLinkActive = true;
    exitPantryMode();
    exitMealPlanMode();
    if (imageActive) exitImageMode();
    importLinkBtn?.classList.add("is-active");
    importLinkPrefix?.classList.remove("hidden");
    importLinkPrefix?.classList.add("flex");
    input.placeholder = IMPORT_PLACEHOLDER;
    input.value = "";
    input.dispatchEvent(new Event("input"));
    input.focus();
}

function exitImportLinkMode() {
    if (!importLinkActive) return;
    importLinkActive = false;
    importLinkBtn?.classList.remove("is-active");
    importLinkPrefix?.classList.add("hidden");
    importLinkPrefix?.classList.remove("flex", "is-invalid");
    input.placeholder = chatInputPlaceholder();
}

// The message to send for what was typed: has a link → as is; a bare domain gets https://; else null
function linkForImport(text) {
    if (/https?:\/\/\S+/i.test(text)) return text;
    const bare = text.match(/(?:^|\s)((?:[a-z0-9-]+\.)+[a-z]{2,}(?:\/\S*)?)/i);
    return bare ? text.replace(bare[1], `https://${bare[1]}`) : null;
}

function showImportHint() {
    const label = importLinkPrefix?.querySelector(".mode-badge-label");
    importLinkPrefix?.classList.add("is-invalid");
    if (label) label.textContent = _t("Needs a link");
    input.focus();
    setTimeout(() => {
        importLinkPrefix?.classList.remove("is-invalid");
        if (label) label.textContent = _t("Import link");
    }, 2500);
}

importLinkBtn?.addEventListener("click", () => {
    closePlusMenu();
    if (importLinkActive) { exitImportLinkMode(); input.focus(); }
    else enterImportLinkMode();
});

document.getElementById("import-link-exit-btn")?.addEventListener("click", () => {
    exitImportLinkMode();
    input.focus();
});

// --- Pantry mode ---
const pantryBtn        = document.getElementById("pantry-btn");
const pantryWelcomeBtn = document.getElementById("pantry-welcome-btn");
const pantryPrefix     = document.getElementById("pantry-prefix");

let pantryActive = false;

// Saved pantry item names (signed-in users); [] when there's none or it can't be loaded
// The server takes messages up to MAX_MESSAGE_CHARS (ai_recipe_app/views.py). A big pantry
// could go over, so saved items are left out from the end until it fits; what was typed and
// what's about to go off always stay.
const MAX_MESSAGE_CHARS = 2000;

function pantryMessage(items, useUp, typed) {
    const build = (list) => `I have: ${list.join(", ")}`
        + (useUp.length ? `. Use these up first, they're about to go off: ${useUp.join(", ")}` : "");
    const keep = new Set([typed, ...useUp].filter(Boolean));
    const list = [...items];
    let message = build(list);
    for (let i = list.length - 1; message.length > MAX_MESSAGE_CHARS && i >= 0; i--) {
        if (keep.has(list[i])) continue;
        list.splice(i, 1);
        message = build(list);
    }
    return message.slice(0, MAX_MESSAGE_CHARS);
}

async function savedPantryNames() {
    if (!window.USER_AUTHENTICATED || !window.ShoppingLists?.getPantry) return [];
    try { return await window.ShoppingLists.getPantry(); } catch { return []; }
}

function enterPantryMode() {
    pantryActive = true;
    exitMealPlanMode();
    exitImportLinkMode();
    pantryBtn?.classList.add("is-active");
    pantryPrefix?.classList.remove("hidden");
    pantryPrefix?.classList.add("flex");
    input.placeholder = _t("potatoes, garlic, chicken...");
    input.value = "";
    input.dispatchEvent(new Event("input"));
    input.focus();
    // Show that the saved pantry will be included
    savedPantryNames().then((names) => {
        if (!pantryActive) return;
        const label = pantryPrefix?.querySelector(".mode-badge-label");
        if (label) label.textContent = names.length ? _t("Pantry · {n} saved", { n: names.length }) : _t("Pantry mode");
        if (names.length) input.placeholder = _t("Anything else? (optional) — press Enter to cook");
    });
}

// Items to use up first in the next pantry message (set by "Use up what's expiring")
let pantryUseUp = [];

// One tap: send the saved pantry straight away (falls back to typing when it's empty)
async function startPantryCooking({ useUp = false } = {}) {
    enterPantryMode();
    if (useUp && window.ShoppingLists?.getExpiring) {
        try { pantryUseUp = await window.ShoppingLists.getExpiring(); } catch { pantryUseUp = []; }
    }
    if ((await savedPantryNames()).length && !abortController) form?.requestSubmit();
}

function exitPantryMode() {
    pantryActive = false;
    pantryBtn?.classList.remove("is-active");
    pantryPrefix?.classList.add("hidden");
    pantryPrefix?.classList.remove("flex");
    input.placeholder = chatInputPlaceholder();
}

pantryBtn?.addEventListener("click", () => {
    if (pantryActive) {
        exitPantryMode();
        input.focus();
    } else {
        enterPantryMode();
    }
});

pantryWelcomeBtn?.addEventListener("click", () => {
    startPantryCooking();
    document.getElementById("chat-form")?.scrollIntoView({ behavior: "smooth", block: "end" });
});


document.getElementById("pantry-exit-btn")?.addEventListener("click", () => {
    exitPantryMode();
    input.focus();
});

// --- Meal plan mode ---
const mealPlanBtn        = document.getElementById("meal-plan-btn");
const mealPlanWelcomeBtn = document.getElementById("meal-plan-welcome-btn");
const mealPlanPrefix     = document.getElementById("meal-plan-prefix");

let mealPlanActive = false;

const mealPlanOptions = document.getElementById("meal-plan-options");

// Chips in the builder: one number of days, any meals (at least one), any goals
mealPlanOptions?.addEventListener("click", (e) => {
    const chip = e.target.closest(".mp-chip");
    if (!chip) return;
    const group = chip.closest(".mp-opt-group")?.dataset.group;
    const on = chip.getAttribute("aria-pressed") === "true";
    if (group === "days") {
        mealPlanOptions.querySelectorAll("[data-days]").forEach((c) => c.setAttribute("aria-pressed", String(c === chip)));
    } else if (group === "meals" && on && mealPlanOptions.querySelectorAll('[data-meal][aria-pressed="true"]').length === 1) {
        return;   // keep at least one meal
    } else {
        chip.setAttribute("aria-pressed", String(!on));
    }
    input.focus();
});

// The request the builder sends, e.g. "Meal plan: 5 days. Meals: Lunch, Dinner. High in protein. Start on Wednesday. no mushrooms"
async function mealPlanRequest(extra) {
    const picked = (sel) => [...(mealPlanOptions?.querySelectorAll(sel) || [])].filter((c) => c.getAttribute("aria-pressed") === "true");
    const days = picked("[data-days]")[0]?.dataset.days || "7";
    const meals = picked("[data-meal]").map((c) => c.dataset.meal);
    const goals = new Set(picked("[data-goal]").map((c) => c.dataset.goal));
    const parts = [`Meal plan: ${_t("{n} days", { n: days })}`];
    if (meals.length && meals.join() !== "breakfast,lunch,dinner") {
        parts.push(_t("Meals: {list}", { list: meals.map((m) => _t(MEAL_PLAN_LABELS[m])).join(", ") }));
    }
    if (goals.has("quick")) parts.push(_t("Quick meals, under 30 minutes"));
    if (goals.has("protein")) parts.push(_t("High in protein"));
    if (goals.has("budget")) parts.push(_t("Budget-friendly"));
    if (goals.has("veg")) parts.push(_t("Vegetarian"));
    if (goals.has("pantry")) {
        // The whole pantry ("300 g chicken"), with the items going off soon (bare names: "chicken") moved first
        const soon = (window.ShoppingLists?.getExpiring ? await window.ShoppingLists.getExpiring().catch(() => []) : [])
            .map((n) => String(n?.name || n || "").toLowerCase()).filter(Boolean);
        const isSoon = (entry) => soon.some((n) => entry.toLowerCase().includes(n));
        const all = [...new Set(await savedPantryNames())].filter(Boolean);
        const names = [...all.filter(isSoon), ...all.filter((e) => !isSoon(e))].slice(0, 25);
        if (names.length) parts.push(_t("Use what I have: {items}", { items: names.join(", ") }));
    }
    parts.push(_t("Start on {day}", { day: localWeekday(WEEKDAYS_EN[new Date().getDay()]) }));
    if (extra) parts.push(extra);
    return parts.join(". ");
}

function enterMealPlanMode() {
    mealPlanActive = true;
    exitPantryMode();
    exitImportLinkMode();
    mealPlanBtn?.classList.add("is-active");
    mealPlanPrefix?.classList.remove("hidden");
    mealPlanPrefix?.classList.add("flex");
    mealPlanOptions?.classList.remove("hidden");
    input.placeholder = _t("Anything else? e.g. no mushrooms, cooking for 4");
    input.value = "";
    input.dispatchEvent(new Event("input"));
    input.focus();
}

function exitMealPlanMode() {
    mealPlanActive = false;
    mealPlanBtn?.classList.remove("is-active");
    mealPlanPrefix?.classList.add("hidden");
    mealPlanPrefix?.classList.remove("flex");
    mealPlanOptions?.classList.add("hidden");
    input.placeholder = chatInputPlaceholder();
}

mealPlanBtn?.addEventListener("click", () => {
    if (mealPlanActive) { exitMealPlanMode(); input.focus(); }
    else { enterMealPlanMode(); }
});

mealPlanWelcomeBtn?.addEventListener("click", () => {
    enterMealPlanMode();
    document.getElementById("chat-form")?.scrollIntoView({ behavior: "smooth", block: "end" });
});

document.getElementById("meal-plan-exit-btn")?.addEventListener("click", () => {
    exitMealPlanMode();
    input.focus();
});

// --- Image to Recipe: "Coming soon" (IMAGE_TO_RECIPE_ENABLED off) — say so instead of opening the mode ---
document.getElementById("image-recipe-soon")?.addEventListener("click", (e) => {
    e.stopPropagation();   // keep the + menu open
    window.showSidebarToast?.("📸 " + _t("Image to Recipe is coming soon"));
});

// --- Image to Recipe mode ---
(function initImageRecipeMode() {
    const btn       = document.getElementById("image-recipe-btn");
    const wrap      = document.getElementById("image-recipe-wrap");
    const fileIn    = document.getElementById("image-recipe-input");
    const preview   = document.getElementById("image-recipe-preview");
    const thumb     = document.getElementById("image-recipe-thumb");
    const removeBtn = document.getElementById("image-recipe-remove");
    const exitBtn   = document.getElementById("image-exit-btn");
    if (!btn) return;

    let objectUrl = null;

    function clearImage() {
        fileIn.value   = "";
        imagePendingFile = null;
        preview?.classList.add("hidden");
        if (objectUrl) { URL.revokeObjectURL(objectUrl); objectUrl = null; }
        if (thumb) thumb.src = "";
    }

    function enterMode() {
        imageActive = true;
        exitPantryMode();
        exitMealPlanMode();
        exitImportLinkMode();
        btn.classList.add("is-active");
        wrap?.classList.remove("hidden");
        wrap?.classList.add("flex");
        input.placeholder = _t("Add a photo above to get its recipe");
        input.value = "";
        input.dispatchEvent(new Event("input"));
        input.disabled = true;
        input.classList.add("input-disabled-image");
    }

    function exitMode() {
        imageActive = false;
        imagePendingFile = null;
        btn.classList.remove("is-active");
        wrap?.classList.add("hidden");
        wrap?.classList.remove("flex");
        clearImage();
        input.disabled = false;
        input.classList.remove("input-disabled-image");
        input.placeholder = _t("What would you like to cook today?");
        input.style.height = "auto";
        input.focus();
    }

    exitImageMode = exitMode;  // expose to module scope for form submit

    btn.addEventListener("click", () => { if (imageActive) exitMode(); else enterMode(); });

    fileIn?.addEventListener("change", () => {
        const file = fileIn.files[0];
        if (!file) return;
        clearImage();
        imagePendingFile = file;
        objectUrl = URL.createObjectURL(file);
        if (thumb) thumb.src = objectUrl;
        preview?.classList.remove("hidden");
    });

    removeBtn?.addEventListener("click", clearImage);
    exitBtn?.addEventListener("click", exitMode);

    // Exit image mode when pantry or meal plan is activated
    document.getElementById("pantry-btn")?.addEventListener("click", exitMode);
    document.getElementById("meal-plan-btn")?.addEventListener("click", exitMode);
    document.getElementById("pantry-welcome-btn")?.addEventListener("click", exitMode);
    document.getElementById("meal-plan-welcome-btn")?.addEventListener("click", exitMode);
}());

// ── Cooking Mode ─────────────────────────────────────────────────────────────
(function initCookingMode() {
    const overlay      = document.getElementById("cook-mode");
    const titleEl      = document.getElementById("cook-mode-title");
    const counterEl    = document.getElementById("cook-step-counter");
    const progressFill = document.getElementById("cook-progress-fill");
    const stepTextEl   = document.getElementById("cook-step-text");
    const timerDisplay = document.getElementById("cook-timer-display");
    const timerToggle  = document.getElementById("cook-timer-toggle");
    const timerMinus   = document.getElementById("cook-timer-minus");
    const timerPlus    = document.getElementById("cook-timer-plus");
    const prevBtn      = document.getElementById("cook-prev");
    const nextBtn      = document.getElementById("cook-next");
    const exitBtn      = document.getElementById("cook-mode-exit");

    if (!overlay) return;

    let steps        = [];
    let cookBlock    = null;   // the recipe being cooked, for "update pantry" at the end
    let currentStep  = 0;
    let timerSecs    = 0;
    let timerRunning = false;
    let timerHandle  = null;

    // ── Timer helpers ────────────────────────────────────────────────────────
    function fmtTime(s) {
        const m = Math.floor(s / 60);
        const sec = s % 60;
        return `${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
    }

    function parseStepTime(text) {
        const m = text.match(/\b(\d+)\s*(hour|hr|minute|min|second|sec)s?\b/i);
        if (!m) return 0;
        const n = parseInt(m[1]);
        const u = m[2].toLowerCase();
        if (u.startsWith("h")) return n * 3600;
        if (u.startsWith("m")) return n * 60;
        return n;
    }

    function playBeep() {
        try {
            const ctx = new (window.AudioContext || window.webkitAudioContext)();
            [0, 0.35, 0.7].forEach(delay => {
                const osc  = ctx.createOscillator();
                const gain = ctx.createGain();
                osc.connect(gain);
                gain.connect(ctx.destination);
                osc.frequency.value = 880;
                gain.gain.setValueAtTime(0.35, ctx.currentTime + delay);
                gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + delay + 0.35);
                osc.start(ctx.currentTime + delay);
                osc.stop(ctx.currentTime + delay + 0.35);
            });
        } catch (_) {}
    }

    function setTimer(secs) {
        timerSecs = Math.max(0, secs);
        timerDisplay.textContent = timerSecs ? fmtTime(timerSecs) : "—";
        timerDisplay.classList.toggle("cook-timer-active", timerSecs > 0);
    }

    function stopTimer() {
        clearInterval(timerHandle);
        timerRunning = false;
        timerToggle.textContent = "▶ " + _t("Start");
        timerToggle.classList.remove("cook-timer-running");
    }

    function tickTimer() {
        timerSecs--;
        timerDisplay.textContent = fmtTime(timerSecs);
        if (timerSecs <= 0) {
            stopTimer();
            timerDisplay.textContent = _t("Done!");
            timerDisplay.classList.add("cook-timer-done");
            playBeep();
        }
    }

    timerToggle?.addEventListener("click", () => {
        if (!timerSecs && !timerRunning) return;
        if (timerRunning) {
            stopTimer();
        } else {
            timerDisplay.classList.remove("cook-timer-done");
            timerRunning = true;
            timerToggle.textContent = "⏸ " + _t("Pause");
            timerToggle.classList.add("cook-timer-running");
            timerHandle = setInterval(tickTimer, 1000);
        }
    });

    timerMinus?.addEventListener("click", () => { stopTimer(); setTimer(timerSecs - 60); });
    timerPlus?.addEventListener("click",  () => { stopTimer(); setTimer(timerSecs + 60); });

    // ── Step navigation ──────────────────────────────────────────────────────
    function renderStep(idx) {
        currentStep = Math.max(0, Math.min(idx, steps.length - 1));
        const total = steps.length;
        counterEl.textContent  = _t("Step {n} of {total}", { n: currentStep + 1, total });
        progressFill.style.width = `${((currentStep + 1) / total) * 100}%`;
        stepTextEl.textContent = steps[currentStep];
        prevBtn.disabled = currentStep === 0;
        nextBtn.textContent = currentStep === total - 1 ? "✅ " + _t("Done!") : _t("Next →");

        // Stop running timer and auto-detect time for new step
        stopTimer();
        timerDisplay.classList.remove("cook-timer-done");
        const detected = parseStepTime(steps[currentStep]);
        setTimer(detected);
    }

    prevBtn?.addEventListener("click", () => renderStep(currentStep - 1));
    nextBtn?.addEventListener("click", () => {
        if (currentStep === steps.length - 1) {
            const block = cookBlock;
            closeCookingMode();
            openPantryUse(block);   // finished cooking: offer to take what it used out of the pantry
        } else {
            renderStep(currentStep + 1);
        }
    });

    // ── Open / close ─────────────────────────────────────────────────────────
    function openCookingMode(bubble, block = bubble) {
        cookBlock = block;
        const title   = (bubble.querySelector("h1")?.textContent ?? "Recipe")
            .replace(/^[^\p{L}]+/u, "").trim();
        const stepEls = bubble.querySelectorAll("ol li");
        steps = Array.from(stepEls).map(li => li.textContent.trim()).filter(Boolean);
        if (!steps.length) return;

        titleEl.textContent = title;
        overlay.classList.remove("hidden");
        document.body.style.overflow = "hidden";
        renderStep(0);
    }

    function closeCookingMode() {
        stopTimer();
        overlay.classList.add("hidden");
        document.body.style.overflow = "";
    }

    exitBtn?.addEventListener("click", closeCookingMode);
    overlay?.addEventListener("click", (e) => {
        if (e.target === overlay) closeCookingMode();
    });
    document.addEventListener("keydown", (e) => {
        if (overlay.classList.contains("hidden")) return;
        if (e.key === "Escape")    closeCookingMode();
        if (e.key === "ArrowRight" || e.key === "ArrowDown") renderStep(currentStep + 1);
        if (e.key === "ArrowLeft"  || e.key === "ArrowUp")   renderStep(currentStep - 1);
    });

    // Delegated click on Cook Now buttons
    messageList?.addEventListener("click", (e) => {
        const btn = e.target.closest(".cook-now-btn");
        if (!btn) return;
        const bubble = btn.closest(".bot-bubble");
        if (bubble) openCookingMode(bubble, recipeBlockOf(btn));
    });
}());

// ── Model picker (chat input) ──
// Lists every model; ones whose provider has no API key yet are greyed out (see llm_models.py)
const modelPicker     = document.getElementById("model-picker");
const modelPickerBtn  = document.getElementById("model-picker-btn");
const modelPickerMenu = document.getElementById("model-picker-menu");
let selectedModel = modelPicker?.querySelector(".model-picker-option.is-active")?.dataset.model || null;

function setModelPickerOpen(open) {
    modelPickerMenu?.classList.toggle("hidden", !open);
    modelPickerBtn?.setAttribute("aria-expanded", open);
    if (open) {
        placeComposerMenu(modelPickerMenu, modelPickerBtn);
        modelPickerMenu.querySelector(".model-picker-option.is-active")?.focus({ preventScroll: true });
        modelPickerMenu.querySelector(".model-picker-option.is-active")?.scrollIntoView({ block: "nearest" });
    }
}

modelPickerBtn?.addEventListener("click", (e) => {
    e.stopPropagation();
    setModelPickerOpen(modelPickerMenu.classList.contains("hidden"));
});

modelPickerMenu?.addEventListener("click", async (e) => {
    const option = e.target.closest(".model-picker-option");
    if (!option) return;
    if (option.dataset.comingSoon) {
        window.showSidebarToast?.(_t("{model} is coming soon", { model: option.dataset.label }));
        return;
    }
    if (option.getAttribute("aria-disabled") === "true") {
        window.showSidebarToast?.(_t("{model} isn't set up yet — add its API key to .env", { model: option.dataset.label }));
        return;
    }
    if (option.dataset.locked) {
        window.location.href = `/billing/?plan=${option.dataset.locked}`;   // needs a higher plan
        return;
    }
    selectedModel = option.dataset.model;
    modelPickerMenu.querySelectorAll(".model-picker-option").forEach((o) => {
        const active = o === option;
        o.classList.toggle("is-active", active);
        o.setAttribute("aria-selected", active);
    });
    document.getElementById("model-picker-label").textContent = option.dataset.label;
    setModelPickerOpen(false);
    input?.focus();
    // Remember it for this session (the choice is also sent with every message)
    fetch("/chat/api/set-model/", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRFToken": getCsrfToken() },
        body: JSON.stringify({ model: selectedModel }),
    }).catch(() => {});
});

document.addEventListener("click", (e) => {
    if (modelPicker && !modelPicker.contains(e.target)) setModelPickerOpen(false);
});
document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !modelPickerMenu?.classList.contains("hidden")) {
        setModelPickerOpen(false);
        modelPickerBtn?.focus();
    }
});

// Failed request (e.g. daily limit reached, 429): show the server's message, with an upgrade link if offered
async function showRequestError(bubble, response, fallback) {
    const data = await response.json().catch(() => ({}));
    bubble.classList.remove("streaming");
    bubble.innerHTML = `<p class="request-error">⚠️ ${escHtml(data.error || fallback)}</p>` +
        (data.upgrade_url ? `<a class="request-upgrade" href="${escHtml(data.upgrade_url)}">${escHtml(_t("See plans →"))}</a>` : "") +
        (data.signin ? `<button type="button" class="request-upgrade signin-nudge-btn">${escHtml(_t("Sign in →"))}</button>` : "");
    if (data.signin) {
        window.ANON_LEFT = 0;
        askToSignIn();
    }
}

// ── Signed-out visitors: one free message, then sign in ──
const DRAFT_KEY = "chatDraftBeforeSignin";

function anonSigninNeeded() {
    return !window.USER_AUTHENTICATED && window.ANON_LEFT === 0;
}

function askToSignIn({ keepDraft = false } = {}) {
    // Signing in reloads the page; keep what they typed so it's waiting afterwards
    if (keepDraft && input?.value.trim()) {
        try { sessionStorage.setItem(DRAFT_KEY, input.value.trim()); } catch { /* storage unavailable */ }
    }
    window.openSigninModal?.();
}

// After each reply: remember what's left, and invite them to sign in once it's used up
function noteAnonLeft(left, bubble) {
    if (typeof left !== "number") return;
    window.ANON_LEFT = left;
    if (left > 0) return;
    if (input) input.placeholder = _t("Sign in to keep chatting…");
    const msg = bubble.closest(".chat-msg");
    if (!msg || msg.querySelector(".signin-nudge")) return;
    const nudge = document.createElement("div");
    nudge.className = "signin-nudge";
    nudge.innerHTML = `
        <div class="signin-nudge-text">
            <p class="signin-nudge-title">${escHtml(_t("Enjoying Recipe Chef?"))} 🍳</p>
            <p>${escHtml(_t("Sign in to keep chatting — it's free, and your recipes, shopping lists and pantry are saved."))}</p>
        </div>
        <button type="button" class="signin-nudge-btn">${escHtml(_t("Sign in to continue"))}</button>`;
    (bubble.parentElement || msg).appendChild(nudge);
}

document.addEventListener("click", (e) => {
    if (e.target.closest(".signin-nudge-btn")) askToSignIn();
});

// Signed in now: put back the message they were about to send
(function restoreDraftAfterSignin() {
    if (!window.USER_AUTHENTICATED || !input) return;
    let draft = null;
    try { draft = sessionStorage.getItem(DRAFT_KEY); sessionStorage.removeItem(DRAFT_KEY); } catch { /* storage unavailable */ }
    if (!draft) return;
    input.value = draft;
    input.dispatchEvent(new Event("input"));
    input.focus();
})();

if (anonSigninNeeded() && input) input.placeholder = _t("Sign in to keep chatting…");

// Small "answered by" label next to the copy buttons when people can switch models
function showModelLabel(bubble, label) {
    if (!label || !modelPicker) return;
    const toolbar = bubble.nextElementSibling;
    if (!toolbar || toolbar.querySelector(".bot-model-label")) return;
    const tag = document.createElement("span");
    tag.className = "bot-model-label";
    tag.textContent = label;
    toolbar.appendChild(tag);
}

// ── Start-up actions from the URL ──
// Kept at the very end: they submit the form, which reads state declared throughout this file
// (e.g. mealPlanActive) — running them earlier hits the let/const temporal dead zone.
(function handleStartupLinks() {
    const params = new URLSearchParams(location.search);
    if (params.get("pantry") === "1" || params.get("pantry") === "expiring") {
        // "Cook with my pantry" / "Use up what's expiring" in the sidebar, app shortcut, reminders
        const useUp = params.get("pantry") === "expiring";
        history.replaceState(null, "", location.pathname);
        startPantryCooking({ useUp });
        return;
    }
    const dish = params.get("q")?.trim();
    if (dish && form && input) {
        // Recipe-suggestion notifications link to /chat/?q=<dish>
        history.replaceState(null, "", location.pathname);
        input.value = dish.slice(0, 200);
        input.dispatchEvent(new Event("input"));
        form.requestSubmit();
    }
})();
