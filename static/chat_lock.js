// Chat passcode dialog for locked chats (templates/partials/chat_lock_modal.html).
// Loaded on every page for signed-in users. Exposes window.ChatLock:
//   ensureUnlocked()  → Promise<bool>   asks for the passcode unless locked chats are already open
//   choosePasscode()  → Promise<string|null>  first lock: pick + confirm a passcode (sent with the lock request)
//   changePasscode()  → Promise<bool>   Settings: set or change it
//   resetPasscode()   → Promise<bool>   forgot it: email code + new passcode
//   lockNow()         → Promise<void>   close locked chats in this session
(function () {
    const modal = document.getElementById("chat-lock-modal");
    if (!modal) return;

    const form      = modal.querySelector("form");
    const titleEl   = document.getElementById("chat-lock-title");
    const descEl    = document.getElementById("chat-lock-desc");
    const errorEl   = document.getElementById("chat-lock-error");
    const submitBtn = document.getElementById("chat-lock-submit");
    const forgotBtn = document.getElementById("chat-lock-forgot");
    const fields    = {};
    modal.querySelectorAll("[data-field]").forEach((label) => {
        fields[label.dataset.field] = { label, input: label.querySelector("input"), caption: label.querySelector("span") };
    });

    const state = {
        hasPasscode: modal.dataset.hasPasscode === "true",
        until: Number(modal.dataset.unlockedUntil) || 0,   // unix seconds
    };
    let current = null;   // { resolve, onSubmit, busyLabel }

    function csrf() {
        return document.querySelector("[name=csrfmiddlewaretoken]")?.value ?? "";
    }

    async function post(url, body) {
        const res = await fetch(url, {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRFToken": csrf() },
            body: JSON.stringify(body || {}),
        });
        const data = await res.json().catch(() => ({}));
        return { ok: res.ok, status: res.status, data };
    }

    function showError(msg) {
        errorEl.textContent = msg || "";
        errorEl.classList.toggle("hidden", !msg);
    }

    function configure({ title, desc, show, passcodeLabel = "Passcode", submit, forgot = false }) {
        titleEl.textContent = title;
        descEl.textContent = desc;
        Object.entries(fields).forEach(([name, f]) => {
            f.label.hidden = !show.includes(name);
            f.input.value = "";
        });
        fields.passcode.caption.textContent = passcodeLabel;
        submitBtn.textContent = submit;
        submitBtn.disabled = false;
        forgotBtn.hidden = !forgot;
        showError("");
        const first = show.map((n) => fields[n].input)[0];
        setTimeout(() => (first || submitBtn).focus(), 30);
    }

    function open(config, onSubmit) {
        configure(config);
        modal.classList.remove("hidden");
        document.body.classList.add("overflow-hidden");
        return new Promise((resolve) => { current = { resolve, onSubmit, submitLabel: config.submit }; });
    }

    function finish(result) {
        modal.classList.add("hidden");
        document.body.classList.remove("overflow-hidden");
        const done = current;
        current = null;
        done?.resolve(result);
    }

    function values() {
        const out = {};
        Object.entries(fields).forEach(([name, f]) => { if (!f.label.hidden) out[name] = f.input.value.trim(); });
        return out;
    }

    function checkNew(v) {
        if (!/^\d{4}$/.test(v.passcode || "")) return _t("Choose a 4-digit passcode.");
        if ("confirm" in v && v.passcode !== v.confirm) return _t("The two passcodes don't match.");
        return "";
    }

    // Digits only in every box
    Object.values(fields).forEach(({ input }) => {
        input.addEventListener("input", () => { input.value = input.value.replace(/\D/g, ""); });
    });

    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!current || submitBtn.disabled) return;
        showError("");
        submitBtn.disabled = true;
        submitBtn.textContent = _t("Please wait…");
        let outcome;
        try {
            outcome = await current.onSubmit(values());
        } catch (err) {
            console.error("chat lock", err);
            outcome = { error: _t("Network error. Please try again.") };
        }
        if (!current) return;
        if (outcome && "result" in outcome) { finish(outcome.result); return; }
        submitBtn.disabled = false;
        submitBtn.textContent = current.submitLabel;
        if (outcome?.error) showError(outcome.error);
    });

    modal.querySelectorAll("[data-lock-close]").forEach((el) => el.addEventListener("click", () => finish(null)));
    document.addEventListener("keydown", (e) => {
        if (e.key === "Escape" && !modal.classList.contains("hidden")) finish(null);
    });

    // ── Flows ─────────────────────────────────────────────

    function isUnlocked() {
        return state.until > Date.now() / 1000;
    }

    function unlockConfig() {
        return {
            title: _t("Enter chat passcode"),
            desc: _t("Locked chats stay open in this browser for 15 minutes."),
            show: ["passcode"], submit: "Unlock", forgot: true,
        };
    }

    async function submitUnlock(v) {
        if (!/^\d{4}$/.test(v.passcode)) return { error: _t("Enter your 4-digit passcode.") };
        const { ok, data } = await post("/chat/api/unlock-chats/", { passcode: v.passcode });
        if (!ok) { fields.passcode.input.value = ""; return { error: data.error || _t("Wrong passcode.") }; }
        state.until = data.until;
        return { result: true };
    }

    function ensureUnlocked() {
        if (!state.hasPasscode || isUnlocked()) return Promise.resolve(true);
        return open(unlockConfig(), submitUnlock).then((r) => r === true);
    }

    function choosePasscode() {
        return open({
            title: _t("Create a chat passcode"),
            desc: _t("You'll need these 4 digits to open locked chats. One passcode covers all of them."),
            show: ["passcode", "confirm"], passcodeLabel: _t("New passcode"), submit: _t("Lock chat"),
        }, async (v) => {
            const err = checkNew(v);
            return err ? { error: err } : { result: v.passcode };
        });
    }

    function changePasscode() {
        if (!state.hasPasscode) {
            return open({
                title: _t("Set a chat passcode"),
                desc: _t("Lock chats from their ⋯ menu in the sidebar. This passcode opens them."),
                show: ["passcode", "confirm"], passcodeLabel: _t("New passcode"), submit: _t("Save passcode"),
            }, async (v) => {
                const err = checkNew(v);
                if (err) return { error: err };
                const { ok, data } = await post("/chat/api/chat-passcode/", { new: v.passcode });
                if (!ok) return { error: data.error || _t("Could not save the passcode.") };
                state.hasPasscode = true;
                return { result: true };
            }).then((r) => r === true);
        }
        return open({
            title: _t("Change chat passcode"),
            desc: _t("Your locked chats stay locked with the new passcode."),
            show: ["current", "passcode", "confirm"], passcodeLabel: _t("New passcode"), submit: _t("Save passcode"), forgot: true,
        }, async (v) => {
            if (!/^\d{4}$/.test(v.current)) return { error: _t("Enter your current passcode.") };
            const err = checkNew(v);
            if (err) return { error: err };
            const { ok, data } = await post("/chat/api/chat-passcode/", { current: v.current, new: v.passcode });
            if (!ok) { fields.current.input.value = ""; return { error: data.error || _t("Could not change the passcode.") }; }
            return { result: true };
        }).then((r) => r === true);
    }

    // Two steps in the same dialog: email a code, then code + new passcode
    function startReset() {
        const sendConfig = {
            title: _t("Reset chat passcode"),
            desc: _t("We'll email a 6-digit code to your account address. Your locked chats stay locked."),
            show: [], submit: _t("Email me a code"),
        };
        const enterConfig = {
            title: _t("Reset chat passcode"),
            desc: _t("Enter the code we emailed you and choose a new passcode."),
            show: ["code", "passcode", "confirm"], passcodeLabel: _t("New passcode"), submit: _t("Save new passcode"),
        };
        const verify = async (v) => {
            if (!/^\d{6}$/.test(v.code)) return { error: _t("Enter the 6-digit code from the email.") };
            const err = checkNew(v);
            if (err) return { error: err };
            const { ok, data } = await post("/chat/api/chat-passcode/reset/verify/", { code: v.code, new: v.passcode });
            if (!ok) return { error: data.error || _t("Could not reset the passcode.") };
            state.until = data.until;   // a reset also opens locked chats
            return { result: true };
        };
        const send = async () => {
            const { ok, status, data } = await post("/chat/api/chat-passcode/reset/");
            if (!ok && status !== 429) return { error: data.error || _t("Could not send the email.") };
            // 429 = a code was emailed less than a minute ago: use that one
            current.onSubmit = verify;
            current.submitLabel = enterConfig.submit;
            configure(enterConfig);
            return {};
        };
        configure(sendConfig);
        current.onSubmit = send;
        current.submitLabel = sendConfig.submit;
    }

    forgotBtn.addEventListener("click", () => { if (current) startReset(); });

    function resetPasscode() {
        const p = open({ title: "", desc: "", show: [], submit: "" }, async () => ({}));
        startReset();
        return p.then((r) => r === true);
    }

    async function lockNow() {
        await post("/chat/api/lock-now/");
        state.until = 0;
    }

    window.ChatLock = {
        ensureUnlocked, choosePasscode, changePasscode, resetPasscode, lockNow, isUnlocked,
        get hasPasscode() { return state.hasPasscode; },
        setHasPasscode(v) { state.hasPasscode = !!v; },
        closeSession() { state.until = 0; },   // the server re-locks when a chat is locked
    };
})();
