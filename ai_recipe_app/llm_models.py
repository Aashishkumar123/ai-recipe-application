"""Chat models users can pick in the chat input.

The Azure OpenAI deployment (ai_recipe_app.chat.llm) is always available as the default.
Other providers' models appear once their API key is configured; model IDs can be overridden
per provider from .env (see settings: OPENAI_MODELS etc.) when providers release new ones.
"""
from dataclasses import dataclass
from functools import lru_cache

from django.conf import settings

DEFAULT_KEY = "default"


@dataclass(frozen=True)
class ModelOption:
    key: str          # "provider:model-id", or "default"
    provider: str     # azure | openai | anthropic | google | mistral
    model_id: str
    label: str
    note: str = ""

    def to_dict(self):
        return {"key": self.key, "provider": self.provider, "label": self.label, "note": self.note}


# provider → (display name, setting holding the API key, setting with an override list, default models)
PROVIDERS = {
    "openai": ("OpenAI", "OPENAI_API_KEY", "OPENAI_MODELS", [
        ("gpt-6.3-astra", "GPT-6.3 Astra", "Most capable"),
        ("gpt-6.2-sol", "GPT-6.2 Sol", "Everyday"),
        ("gpt-6-luna", "GPT-6 Luna", "Fastest"),
    ]),
    "anthropic": ("Anthropic", "ANTHROPIC_API_KEY", "ANTHROPIC_MODELS", [
        ("claude-opus-5-5", "Claude Opus 5.5", "Most capable"),
        ("claude-sonnet-5-5", "Claude Sonnet 5.5", "Balanced"),
        ("claude-haiku-5-5", "Claude Haiku 5.5", "Fastest"),
    ]),
    "google": ("Google", "GOOGLE_API_KEY", "GOOGLE_MODELS", [
        ("gemini-4-hydrogen", "Gemini 4 Hydrogen", "Latest"),
        ("gemini-3.8-flash", "Gemini 3.8 Flash", "Fast"),
        ("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite", "Fastest"),
    ]),
    "mistral": ("Mistral", "MISTRAL_API_KEY", "MISTRAL_MODELS", [
        ("mistral-large-4", "Mistral Large 4", "Most capable"),
        ("mistral-small-latest", "Mistral Small", "Fast"),
    ]),
}


def _parse_override(value: str) -> list[tuple[str, str, str]]:
    """"gpt-x=GPT X,gpt-y" → [("gpt-x", "GPT X", ""), ("gpt-y", "gpt-y", "")]."""
    models = []
    for part in value.split(","):
        model_id, _, label = part.strip().partition("=")
        if model_id.strip():
            models.append((model_id.strip(), label.strip() or model_id.strip(), ""))
    return models


def default_option() -> ModelOption:
    return ModelOption(DEFAULT_KEY, "azure", settings.AZURE_DEPLOYMENT_NAME, "Recipe Chef default", "Azure OpenAI")


def available_models() -> list[ModelOption]:
    options = [default_option()]
    for provider, (_name, key_setting, override_setting, defaults) in PROVIDERS.items():
        if not getattr(settings, key_setting, ""):
            continue
        models = _parse_override(getattr(settings, override_setting, "")) or defaults
        options += [ModelOption(f"{provider}:{mid}", provider, mid, label, note) for mid, label, note in models]
    return options


def resolve(key: str | None) -> ModelOption:
    """The option for a key, or the default when it's unknown or its provider isn't configured."""
    return next((o for o in available_models() if o.key == key), default_option())


def grouped_models() -> list[dict]:
    """Every model grouped by provider, for the picker. Models whose provider has no API key yet
    are listed with available=False (shown greyed out, not selectable)."""
    groups = [{"provider": "Recipe Chef", "key_setting": "", "models": [{**default_option().to_dict(), "available": True}]}]
    for provider, (name, key_setting, override_setting, defaults) in PROVIDERS.items():
        configured = bool(getattr(settings, key_setting, ""))
        models = _parse_override(getattr(settings, override_setting, "")) or defaults
        groups.append({
            "provider": name,
            "key_setting": key_setting,
            "models": [{**ModelOption(f"{provider}:{mid}", provider, mid, label, note).to_dict(), "available": configured}
                       for mid, label, note in models],
        })
    return groups


@lru_cache(maxsize=32)
def langchain_model(provider: str, model_id: str):
    """LangChain chat model for OpenAI / Google / Mistral (Claude uses the Anthropic SDK directly)."""
    if provider == "openai":
        from langchain_openai import ChatOpenAI
        # No temperature: current GPT reasoning models only accept the default
        return ChatOpenAI(model=model_id, api_key=settings.OPENAI_API_KEY, max_retries=2)
    if provider == "google":
        from langchain_google_genai import ChatGoogleGenerativeAI
        return ChatGoogleGenerativeAI(model=model_id, google_api_key=settings.GOOGLE_API_KEY, temperature=0.4, max_retries=2)
    if provider == "mistral":
        from langchain_mistralai import ChatMistralAI
        return ChatMistralAI(model=model_id, api_key=settings.MISTRAL_API_KEY, temperature=0.4, max_retries=2)
    raise ValueError(f"No LangChain model for provider {provider!r}")
