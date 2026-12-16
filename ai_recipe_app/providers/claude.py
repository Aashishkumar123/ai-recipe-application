"""Claude chat models, called through the official Anthropic SDK (streamed text)."""
import json
from collections.abc import Iterator
from functools import lru_cache

import anthropic
from django.conf import settings
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from loguru import logger

# Opus and Sonnet can re-run a policy-declined request on a server-chosen fallback model
SERVER_FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}
MAX_TOKENS = 64000   # streamed, so a generous ceiling doesn't risk HTTP timeouts
# Shown when Claude declines before writing anything; same shape as the app's off-topic reply
REFUSAL_REPLY = json.dumps({"mode": "off_topic", "message": "Sorry, I can't help with that request."})


@lru_cache(maxsize=1)
def _client() -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY or None)


def _to_messages(history: list[BaseMessage], user_text: str) -> list[dict]:
    messages = []
    for msg in history:
        role = "user" if isinstance(msg, HumanMessage) else "assistant" if isinstance(msg, AIMessage) else None
        if role and str(msg.content).strip() and (messages or role == "user"):   # must start with a user turn
            messages.append({"role": role, "content": str(msg.content)})
    messages.append({"role": "user", "content": user_text})
    return messages


def stream_claude(model_id: str, system_prompt: str, history: list[BaseMessage], user_text: str) -> Iterator[str]:
    params = {
        "model": model_id,
        "max_tokens": MAX_TOKENS,
        # The system prompt is the same on every turn of a chat, so cache it
        "system": [{"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}],
        "messages": _to_messages(history, user_text),
        "output_config": {"effort": "medium"},
    }
    if model_id in SERVER_FALLBACK_MODELS:
        stream_manager = _client().beta.messages.stream(
            **params, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        )
    else:
        stream_manager = _client().messages.stream(**params)

    emitted = False
    with stream_manager as stream:
        for text in stream.text_stream:
            emitted = True
            yield text
        final = stream.get_final_message()

    if final.stop_reason == "refusal":
        category = getattr(final.stop_details, "category", None) if final.stop_details else None
        logger.warning("claude refusal | model={} category={} partial={}", model_id, category, emitted)
        if not emitted:
            yield REFUSAL_REPLY
    elif final.stop_reason == "max_tokens":
        logger.warning("claude hit max_tokens | model={}", model_id)
