"""Per-IP limits: failed sign-in attempts, sign-in codes sent, and what signed-out visitors
can use (free chat messages, step tips).

Counters live in Django's default cache. Production runs several gunicorn workers, so that
cache has to be shared between processes (settings use a file-based cache for this).
"""

import time

from django.conf import settings
from django.core.cache import cache

SIGNIN_FAILS_PER_IP = 20          # wrong codes from one address...
SIGNIN_FAILS_WINDOW = 15 * 60     # ...within this many seconds, then it has to wait


def client_ip(request) -> str:
    """The visitor's address. Behind nginx REMOTE_ADDR is the proxy, and nginx appends the
    real client to X-Forwarded-For, so the last entry is the one nginx added (anything
    before it came from the client and can be made up)."""
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return request.META.get("REMOTE_ADDR", "")


CODES_PER_IP_MINUTE = 3           # sign-in codes one address may ask for (to any emails)
CODES_PER_IP_HOUR = 10


def take_send_slot(request) -> int:
    """Count a code request from this IP. Returns 0 if it may go ahead, otherwise the seconds
    to wait (and nothing is counted)."""
    if not settings.RATE_LIMITS:
        return 0
    key = f"signin-sends:{client_ip(request)}"
    now = time.time()
    sent = [t for t in (cache.get(key) or []) if now - t < 3600]
    last_minute = [t for t in sent if now - t < 60]
    waits = []
    if len(last_minute) >= CODES_PER_IP_MINUTE:
        waits.append(60 - (now - last_minute[-CODES_PER_IP_MINUTE]))
    if len(sent) >= CODES_PER_IP_HOUR:
        waits.append(3600 - (now - sent[-CODES_PER_IP_HOUR]))
    if waits:
        return max(1, int(max(waits) + 0.999))
    cache.set(key, sent + [now], 3600)
    return 0


def _key(request) -> str:
    return f"signin-fails:{client_ip(request)}"


def signin_blocked(request) -> bool:
    if not settings.RATE_LIMITS:
        return False
    return (cache.get(_key(request)) or 0) >= SIGNIN_FAILS_PER_IP


def record_signin_failure(request) -> None:
    key = _key(request)
    cache.add(key, 0, SIGNIN_FAILS_WINDOW)   # starts the window on the first failure
    try:
        cache.incr(key)
    except ValueError:                        # expired between add and incr
        cache.set(key, 1, SIGNIN_FAILS_WINDOW)


DAY = 24 * 60 * 60


def ip_count(request, bucket: str) -> int:
    """How many times this IP used `bucket` in the current day-long window (0 when off)."""
    if not settings.RATE_LIMITS:
        return 0
    return cache.get(f"{bucket}:{client_ip(request)}") or 0


def ip_count_add(request, bucket: str, window: int = DAY) -> None:
    if not settings.RATE_LIMITS:
        return
    key = f"{bucket}:{client_ip(request)}"
    cache.add(key, 0, window)                 # starts the window on first use
    try:
        cache.incr(key)
    except ValueError:                        # expired between add and incr
        cache.set(key, 1, window)
