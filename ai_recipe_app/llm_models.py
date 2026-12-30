"""Chat models users can pick in the chat input.

The Azure OpenAI deployment (ai_recipe_app.chat.llm) is always available as the default.
Other providers' models show as "Coming soon" until OTHER_MODELS_ENABLED is true; then they
appear once their API key is configured. Model IDs can be overridden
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
    tier: str = "free"   # lowest plan that can use it (see billing/plans.py)

    def to_dict(self):
        return {"key": self.key, "provider": self.provider, "label": self.label, "note": self.note, "tier": self.tier}


# provider → (display name, setting holding the API key, setting with an override list,
#             default models as (id, label, note, lowest plan))
PROVIDERS = {
    "openai": ("OpenAI", "OPENAI_API_KEY", "OPENAI_MODELS", [
        ("gpt-6.3-astra", "GPT-6.3 Astra", "Most capable", "pro"),
        ("gpt-6.2-sol", "GPT-6.2 Sol", "Everyday", "plus"),
        ("gpt-6-luna", "GPT-6 Luna", "Fastest", "plus"),
    ]),
    "anthropic": ("Anthropic", "ANTHROPIC_API_KEY", "ANTHROPIC_MODELS", [
        ("claude-opus-5-5", "Claude Opus 5.5", "Most capable", "pro"),
        ("claude-sonnet-5-5", "Claude Sonnet 5.5", "Balanced", "plus"),
        ("claude-haiku-5-5", "Claude Haiku 5.5", "Fastest", "plus"),
    ]),
    "google": ("Google", "GOOGLE_API_KEY", "GOOGLE_MODELS", [
        ("gemini-4-hydrogen", "Gemini 4 Hydrogen", "Latest", "pro"),
        ("gemini-3.8-flash", "Gemini 3.8 Flash", "Fast", "plus"),
        ("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite", "Fastest", "plus"),
    ]),
    "mistral": ("Mistral", "MISTRAL_API_KEY", "MISTRAL_MODELS", [
        ("mistral-large-4", "Mistral Large 4", "Most capable", "pro"),
        ("mistral-small-latest", "Mistral Small", "Fast", "plus"),
    ]),
}


def _parse_override(value: str) -> list[tuple[str, str, str, str]]:
    """"gpt-x=GPT X@plus,gpt-y" → [("gpt-x", "GPT X", "", "plus"), ("gpt-y", "gpt-y", "", "pro")].

    An optional @plus / @pro suffix sets the lowest plan; overridden models are Pro unless stated.
    """
    models = []
    for part in value.split(","):
        part, _, tier = part.strip().partition("@")
        model_id, _, label = part.partition("=")
        if model_id.strip():
            tier = tier.strip() if tier.strip() in ("free", "plus", "pro") else "pro"
            models.append((model_id.strip(), label.strip() or model_id.strip(), "", tier))
    return models


def default_option() -> ModelOption:
    return ModelOption(DEFAULT_KEY, "azure", settings.AZURE_DEPLOYMENT_NAME, "Recipe Chef default", "Azure OpenAI")


def available_models() -> list[ModelOption]:
    options = [default_option()]
    if not settings.OTHER_MODELS_ENABLED:
        return options
    for provider, (_name, key_setting, override_setting, defaults) in PROVIDERS.items():
        if not getattr(settings, key_setting, ""):
            continue
        models = _parse_override(getattr(settings, override_setting, "")) or defaults
        options += [ModelOption(f"{provider}:{mid}", provider, mid, label, note, tier) for mid, label, note, tier in models]
    return options


def _allowed(option: ModelOption, plan: str | None) -> bool:
    from billing.plans import plan_at_least
    return plan is None or plan_at_least(plan, option.tier)


def resolve(key: str | None, plan: str | None = None) -> ModelOption:
    """The option for a key, or the default when it's unknown, its provider isn't configured,
    or (when plan is given) it needs a higher plan."""
    option = next((o for o in available_models() if o.key == key), None)
    return option if option and _allowed(option, plan) else default_option()


def grouped_models(plan: str | None = None) -> list[dict]:
    """Every model grouped by provider, for the picker. coming_soon=True: other providers are switched
    off (OTHER_MODELS_ENABLED). available=False: not usable (coming soon, or the provider has no API key;
    greyed out). locked=True: needs a higher plan than `plan` (shown with an upgrade badge)."""
    enabled = settings.OTHER_MODELS_ENABLED
    default = default_option()
    groups = [{"provider": "Recipe Chef", "key_setting": "",
               "models": [{**default.to_dict(), "available": True, "locked": False, "coming_soon": False}]}]
    for provider, (name, key_setting, override_setting, defaults) in PROVIDERS.items():
        configured = enabled and bool(getattr(settings, key_setting, ""))
        models = _parse_override(getattr(settings, override_setting, "")) or defaults
        options = [ModelOption(f"{provider}:{mid}", provider, mid, label, note, tier) for mid, label, note, tier in models]
        groups.append({
            "provider": name,
            "key_setting": key_setting,
            "models": [{**o.to_dict(), "available": configured, "locked": not _allowed(o, plan),
                        "coming_soon": not enabled} for o in options],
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
