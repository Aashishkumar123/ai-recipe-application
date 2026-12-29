// Share modal logic — loaded only on the chat page.

const shareBtn          = document.getElementById("share-btn");
const shareModal        = document.getElementById("share-modal");
const shareBackdrop     = document.getElementById("share-backdrop");
const shareModalClose   = document.getElementById("share-modal-close");
const shareStatePrivate = document.getElementById("share-state-private");
const shareStatePublic  = document.getElementById("share-state-public");
const shareLoading      = document.getElementById("share-loading");
const sharePublicUrl    = document.getElementById("share-public-url");
const shareCopyBtn      = document.getElementById("share-copy-btn");
const shareMakePublic   = document.getElementById("share-make-public-btn");
const shareMakePrivate  = document.getElementById("share-make-private-btn");
const shareKeepPrivate  = document.getElementById("share-keep-private-btn");
const shareDoneBtn      = document.getElementById("share-done-btn");

// Synced with server — updated after each toggle
let chatIsPublic = typeof _chatIsPublic !== "undefined" ? _chatIsPublic : false;

function getCsrf() {
    return document.querySelector("[name=csrfmiddlewaretoken]")?.value ?? "";
}

// Set when the dialog is opened from a sidebar ⋯ menu for a chat other than the open one
let shareTargetId = null;

function getActiveChatId() {
    return shareTargetId || openChatId();
}

// The chat shown on this page
function openChatId() {
    // Prefer the JS-tracked ID (chat.js sets currentChatId), fall back to URL
    if (typeof currentChatId !== "undefined" && currentChatId) return currentChatId;
    const parts = window.location.pathname.replace(/\/$/, "").split("/");
    const last = parts[parts.length - 1];
    return last.length === 36 ? last : null;
}

function showShareState(isPublic, publicUrl) {
    shareStatePrivate.classList.toggle("hidden", isPublic);
    shareStatePublic.classList.toggle("hidden", !isPublic);
    if (isPublic && publicUrl) sharePublicUrl.textContent = publicUrl;
}

function openShareModal() {
    const chatId = getActiveChatId();
    if (!chatId) {
        alert(_t("Send a message first before sharing."));
        return;
    }
    // Reset copy button label
    if (shareCopyBtn) shareCopyBtn.textContent = _t("Copy");
    showShareState(chatIsPublic, `${window.location.origin}/chat/public/${chatId}/`);
    shareModal?.classList.remove("hidden");
}

function closeShareModal() {
    shareModal?.classList.add("hidden");
    shareTargetId = null;
}

// Sidebar ⋯ menu → Share (static/sidebar.js)
window.openShareFor = function (chatId, isPublic) {
    shareTargetId = chatId;
    if (shareCopyBtn) shareCopyBtn.textContent = _t("Copy");
    showShareState(isPublic, isPublic ? `${window.location.origin}/chat/public/${chatId}/` : "");
    shareModal?.classList.remove("hidden");
};

// Arrived from the ⋯ menu on another page (/chat/<id>/#share)
if (window.location.hash === "#share" && getActiveChatId()) {
    history.replaceState(null, "", window.location.pathname + window.location.search);
    openShareModal();
}

shareBtn?.addEventListener("click", openShareModal);
shareModalClose?.addEventListener("click", closeShareModal);
shareBackdrop?.addEventListener("click", closeShareModal);
shareKeepPrivate?.addEventListener("click", closeShareModal);
shareDoneBtn?.addEventListener("click", closeShareModal);

document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && shareModal && !shareModal.classList.contains("hidden")) closeShareModal();
});

async function toggleShare(makePublic) {
    const chatId = getActiveChatId();
    if (!chatId) return;

    shareLoading?.classList.remove("hidden");
    try {
        const res = await fetch("/chat/api/share-chat/", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRFToken": getCsrf() },
            body: JSON.stringify({ chat_id: chatId, public: makePublic }),
        });
        const data = await res.json();
        if (!res.ok) { alert(data.error || _t("Failed to update share settings.")); return; }
        if (chatId === openChatId()) chatIsPublic = data.is_public;
        showShareState(data.is_public, data.public_url);
        document.querySelectorAll(`.chat-menu-btn[data-chat-id="${chatId}"]`)
            .forEach((btn) => { btn.dataset.public = data.is_public ? "true" : "false"; });
    } catch (err) {
        console.error("Share toggle error", err);
        alert(_t("Network error. Please try again."));
    } finally {
        shareLoading?.classList.add("hidden");
    }
}

shareMakePublic?.addEventListener("click",  () => toggleShare(true));
shareMakePrivate?.addEventListener("click", () => toggleShare(false));

shareCopyBtn?.addEventListener("click", async () => {
    const url = sharePublicUrl?.textContent?.trim();
    if (!url) return;
    try {
        await navigator.clipboard.writeText(url);
        shareCopyBtn.textContent = _t("Copied!");
        setTimeout(() => { shareCopyBtn.textContent = _t("Copy"); }, 2000);
    } catch {
        // Fallback for browsers that don't allow clipboard in certain contexts
        sharePublicUrl?.select?.();
    }
});
