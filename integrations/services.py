"""Helpers for integrations: parsing saved bot replies, iCalendar feeds, Todoist and webhooks."""
import hashlib
import hmac
import ipaddress
import json
import re
import socket
from datetime import date, timedelta
from urllib.parse import urlparse

import httpx
from django.utils import timezone
from loguru import logger
from ui.i18n import gettext as _t

TODOIST_API = "https://api.todoist.com/api/v1"
WEBHOOK_TIMEOUT = 5
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MEALS = ("breakfast", "lunch", "dinner", "snack")


# ── Saved bot replies ─────────────────────────────────────────

def parse_bot_json(raw: str) -> dict | None:
    """Parse the raw LLM JSON stored on a bot ChatMessage; None if it isn't JSON."""
    if not raw:
        return None
    clean = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.IGNORECASE)
    try:
        data = json.loads(clean)
    except (json.JSONDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def strip_markdown_links(text: str) -> str:
    """'[basil](https://…)' → 'basil'."""
    return re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text or "")


# ── Calendar feed ─────────────────────────────────────────────

def _ics_escape(text: str) -> str:
    return (text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _ics_fold(line: str) -> str:
    """Fold content lines to 75 octets as RFC 5545 requires."""
    encoded = line.encode()
    if len(encoded) <= 75:
        return line
    parts, current = [], b""
    for ch in line:
        b = ch.encode()
        if len(current) + len(b) > (75 if not parts else 74):
            parts.append(current.decode())
            current = b""
        current += b
    parts.append(current.decode())
    return "\r\n ".join(parts)


def _plan_day_dates(days: list, start: date) -> list[date]:
    """Map plan days to dates: weekday names → next occurrence on/after start, else consecutive days."""
    dates, cursor = [], start
    for i, day in enumerate(days):
        name = str(day.get("day", "")).strip().lower()
        if name in WEEKDAYS:
            offset = (WEEKDAYS.index(name) - cursor.weekday()) % 7
            target = cursor + timedelta(days=offset)
        else:
            target = start + timedelta(days=i)
        dates.append(target)
        cursor = target + timedelta(days=1)
    return dates


def build_meal_plan_calendar(messages, base_url: str = "") -> str:
    """Render meal-plan bot messages as an iCalendar feed with one all-day event per plan day."""
    stamp = timezone.now().strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Recipe Chef//Meal Plans//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:Recipe Chef meal plans",
    ]
    for msg in messages:
        plan = parse_bot_json(msg.raw_content)
        if not plan or plan.get("mode") != "meal_plan":
            continue
        days = [d for d in plan.get("days", []) if isinstance(d, dict)]
        start = timezone.localtime(msg.timestamp).date()
        for i, (day, when) in enumerate(zip(days, _plan_day_dates(days, start))):
            meals = [(m, day[m]) for m in MEALS if isinstance(day.get(m), dict) and day[m].get("name")]
            if not meals:
                continue
            summary = "🍽️ " + " · ".join(meal["name"] for _, meal in meals)
            description = "\n".join(
                f"{m.capitalize()}: {meal['name']}" + (f" — {meal['note']}" if meal.get("note") else "")
                for m, meal in meals
            )
            description += f"\n\n{plan.get('title', 'Meal plan')} — open in Recipe Chef: {base_url}/chat/{msg.chat_id}/"
            lines += [
                "BEGIN:VEVENT",
                f"UID:meal-{msg.pk}-{i}@recipe-chef",
                f"DTSTAMP:{stamp}",
                f"DTSTART;VALUE=DATE:{when.strftime('%Y%m%d')}",
                f"DTEND;VALUE=DATE:{(when + timedelta(days=1)).strftime('%Y%m%d')}",
                f"SUMMARY:{_ics_escape(summary)}",
                f"DESCRIPTION:{_ics_escape(description)}",
                "TRANSP:TRANSPARENT",
                "END:VEVENT",
            ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(_ics_fold(line) for line in lines) + "\r\n"


# ── Todoist ───────────────────────────────────────────────────

class TodoistError(Exception):
    pass


def _todoist_request(method: str, path: str, token: str, **kwargs) -> dict:
    try:
        res = httpx.request(method, f"{TODOIST_API}{path}",
                            headers={"Authorization": f"Bearer {token}"}, timeout=10, **kwargs)
    except httpx.HTTPError as exc:
        raise TodoistError("Couldn't reach Todoist. Please try again.") from exc
    if res.status_code in (401, 403):
        raise TodoistError("Todoist rejected the token. Check it and try again.")
    if res.status_code >= 400:
        raise TodoistError(_t("Todoist returned an error ({code}).", code=res.status_code))
    return res.json()


def todoist_account_name(token: str) -> str:
    user = _todoist_request("GET", "/user", token)
    return user.get("full_name") or user.get("email") or "Todoist"


def todoist_add_shopping_list(token: str, title: str, items: list[str]) -> int:
    """Create a parent task for the recipe with one sub-task per ingredient; returns items added."""
    parent = _todoist_request("POST", "/tasks", token, json={"content": f"🛒 {title}"})
    for item in items:
        _todoist_request("POST", "/tasks", token, json={"content": item, "parent_id": parent["id"]})
    return len(items)


# ── Webhooks ──────────────────────────────────────────────────

class WebhookURLError(ValueError):
    pass


def validate_webhook_url(url: str) -> str:
    """Require https and a public host, so webhooks can't be pointed at internal services."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise WebhookURLError("Webhook URL must start with https://")
    try:
        infos = socket.getaddrinfo(parsed.hostname, parsed.port or 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise WebhookURLError("Couldn't resolve that host.") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise WebhookURLError("Webhook URL must point to a public internet address.")
    return url


def sign_payload(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def deliver_webhook(integration, event: str, payload: dict) -> str:
    """POST a signed event to the user's webhook URL and record the outcome. Returns a status string."""
    body = json.dumps({"event": event, "sent_at": timezone.now().isoformat(), "data": payload},
                      ensure_ascii=False).encode()
    try:
        validate_webhook_url(integration.webhook_url)
        res = httpx.post(
            integration.webhook_url,
            content=body,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "RecipeChef-Webhook/1.0",
                "X-RecipeChef-Event": event,
                "X-RecipeChef-Signature": sign_payload(integration.webhook_secret, body),
            },
            timeout=WEBHOOK_TIMEOUT,
            follow_redirects=False,
        )
        status = f"{res.status_code} {res.reason_phrase}".strip()
    except WebhookURLError as exc:
        status = f"Blocked: {exc}"
    except httpx.HTTPError as exc:
        status = f"Failed: {type(exc).__name__}"
    logger.info("webhook delivered | user={} event={} status={}", integration.user_id, event, status)
    integration.webhook_last_status = status[:120]
    integration.webhook_last_delivery_at = timezone.now()
    integration.save(update_fields=["webhook_last_status", "webhook_last_delivery_at"])
    return status


def serialize_message(msg, request=None) -> dict:
    content = msg.content
    if msg.sender == "bot":
        from ai_recipe_app.utils import html_to_text
        content = msg.raw_content or html_to_text(msg.content)
    image = None
    if msg.image:
        image = request.build_absolute_uri(msg.image.url) if request else msg.image.url
    return {"sender": msg.sender, "content": content, "image": image, "timestamp": msg.timestamp.isoformat()}
