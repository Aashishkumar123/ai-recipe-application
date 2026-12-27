import re
import html as html_lib
from datetime import timedelta

from django.db.models import Max
from django.db.models.functions import Coalesce, Greatest
from django.utils import timezone


def html_to_text(raw: str) -> str:
    """Convert rendered bot HTML to clean structured text for LLM history.

    Strips JavaScript-injected UI sections (YouTube videos, unit toggles)
    and converts semantic HTML (headings, lists, paragraphs) to plain text
    so the model receives a readable recipe rather than tag soup.
    """
    # ── Remove JS-injected UI blocks ──────────────────────────────────────
    # YouTube section is always appended last — truncate from there
    text = re.sub(
        r'<div[^>]*class="[^"]*recipe-videos[^"]*".*',
        '', raw, flags=re.DOTALL | re.IGNORECASE,
    )
    # Unit-toggle widget
    text = re.sub(
        r'<div[^>]*class="[^"]*unit-toggle[^"]*"[^>]*>.*?</div>',
        '', text, flags=re.DOTALL | re.IGNORECASE,
    )

    # UI buttons (Cook Now, Send to Todoist) carry no recipe content
    text = re.sub(r'<button[^>]*>.*?</button>', '', text, flags=re.DOTALL | re.IGNORECASE)

    # ── Headings ──────────────────────────────────────────────────────────
    text = re.sub(r'<h1[^>]*>(.*?)</h1>', r'\n# \1\n',   text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r'<h2[^>]*>(.*?)</h2>', r'\n## \1\n',  text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r'<h3[^>]*>(.*?)</h3>', r'\n### \1\n', text, flags=re.DOTALL | re.IGNORECASE)

    # ── Ordered lists (preserve step numbers) ────────────────────────────
    def _numbered(m):
        idx = 0
        def _li(li_m):
            nonlocal idx
            idx += 1
            return f'\n{idx}. {li_m.group(1)}'
        return re.sub(r'<li[^>]*>(.*?)</li>', _li, m.group(0), flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r'<ol[^>]*>.*?</ol>', _numbered, text, flags=re.DOTALL | re.IGNORECASE)

    # ── Unordered list items ──────────────────────────────────────────────
    text = re.sub(r'<li[^>]*>(.*?)</li>', r'\n- \1', text, flags=re.DOTALL | re.IGNORECASE)

    # ── Paragraphs and line breaks ────────────────────────────────────────
    text = re.sub(r'<br\s*/?>', '\n', text, flags=re.IGNORECASE)
    text = re.sub(r'<p[^>]*>(.*?)</p>', r'\n\1\n', text, flags=re.DOTALL | re.IGNORECASE)

    # ── Strip remaining tags ──────────────────────────────────────────────
    text = re.sub(r'<[^>]+>', '', text)

    # ── Decode entities and normalise whitespace ──────────────────────────
    text = html_lib.unescape(text)
    text = re.sub(r'[ \t]+', ' ', text)
    text = re.sub(r'\n{3,}', '\n\n', text)

    return text.strip()


def delete_chats(chats) -> int:
    """Delete a Chat queryset along with any images uploaded in its messages."""
    from .models import ChatMessage

    for msg in ChatMessage.objects.filter(chat__in=chats).exclude(image="").exclude(image=None):
        msg.image.delete(save=False)
    count = chats.count()
    chats.delete()
    return count


def purge_expired_chats(user) -> list:
    """Delete the user's unpinned chats with no activity within their retention window.

    Returns the ids of the deleted chats.
    """
    if not user.history_retention_days:
        return []
    cutoff = timezone.now() - timedelta(days=user.history_retention_days)
    # updated_at isn't bumped by new messages, so last activity is the latest message
    expired_ids = list(
        user.chats.filter(is_pinned=False, is_locked=False)
        .annotate(last_activity=Greatest("updated_at", Coalesce(Max("messages__timestamp"), "updated_at")))
        .filter(last_activity__lt=cutoff)
        .values_list("id", flat=True)
    )
    delete_chats(user.chats.filter(id__in=expired_ids))
    return expired_ids
