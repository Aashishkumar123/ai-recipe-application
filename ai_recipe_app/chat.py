from collections.abc import Iterator
from langchain_core.messages import SystemMessage, HumanMessage, BaseMessage
from langchain_core.output_parsers import StrOutputParser
from django.conf import settings
from loguru import logger
from authentication.diet import allergy_labels
from .prompt import RECIPE_SYSTEM_PROMPT, USER_PROFILE_BLOCK
from langchain_openai import AzureChatOpenAI


logger.info(
    "Initialising AzureChatOpenAI | model={} temperature=0 max_retries=2",
    settings.AZURE_DEPLOYMENT_NAME,
)

llm = AzureChatOpenAI(
    api_key= settings.AZURE_OPENAI_API_KEY,
    azure_endpoint=settings.AZURE_OPENAI_ENDPOINT,
    azure_deployment=settings.AZURE_DEPLOYMENT_NAME,
    api_version="2025-04-01-preview",
    temperature=0.4,
    max_tokens=None,
    timeout=None,
    max_retries=2,
)
logger.success("AzureChatOpenAI ready | model={}", settings.AZURE_DEPLOYMENT_NAME)

_parser = StrOutputParser()


def _build_system_prompt(language: str, user=None) -> str:
    base = RECIPE_SYSTEM_PROMPT.substitute(language=language)

    if user is None or not user.is_authenticated or not user.personalization_enabled:
        return base

    lines = []
    if user.cooking_skill:
        lines.append(f"- Cooking skill: {user.cooking_skill.capitalize()}")
    if user.default_servings:
        lines.append(f"- Default serving size: {user.default_servings}")
    if user.dietary_restrictions:
        restrictions = ", ".join(r.title() for r in user.dietary_restrictions)
        lines.append(f"- Dietary restrictions: {restrictions}")
    if user.allergies:
        lines.append(f"- ALLERGIES (severe): {', '.join(allergy_labels(user.allergies))}")
    if user.avoid_ingredients:
        lines.append(f"- Ingredients they avoid: {', '.join(user.avoid_ingredients)}")
    if user.cuisine_preferences:
        cuisines = ", ".join(c.title() for c in user.cuisine_preferences)
        lines.append(f"- Preferred cuisines: {cuisines}")

    if not lines:
        return base

    profile_block = "\n".join(lines)
    return base + USER_PROFILE_BLOCK.substitute(profile_block=profile_block)


def identify_dish_from_image(image_bytes: bytes, language: str = "English") -> dict:
    """Identify the dish shown in an image.

    Returns {"dish": str, "confidence": str} on success, or
    {"dish": None, "error": str} when the dish cannot be determined.

    TODO: swap the body below for a real multimodal model call that passes
    IMAGE_IDENTIFY_PROMPT and the image bytes once an image-capable model is
    configured.
    """
    logger.info("identify_dish_from_image | bytes={} language={}", len(image_bytes), language)
    # Stub — image model not yet configured
    return {"dish": None, "confidence": None, "error": "Could not identify the specific dish."}


def stream_recipe(
    dish_name: str,
    language: str = "English",
    history: list[BaseMessage] | None = None,
    user=None,
    model_key: str | None = None,
    private: bool = False,
) -> Iterator[str]:
    """Yield recipe tokens, including prior conversation turns for context.

    model_key picks the chat model (see llm_models); unknown or unconfigured keys use the default.
    private (temporary chats): nothing the user wrote or got back goes to the logs.
    """
    from .llm_models import langchain_model, resolve

    history = history or []
    option = resolve(model_key)
    shown = "(temporary)" if private else dish_name
    logger.info(
        "stream_recipe START | dish={!r} language={} history_turns={} user={} model={}",
        shown, language, len(history), user, option.key,
    )

    system_prompt = _build_system_prompt(language, user)
    messages: list[BaseMessage] = [
        SystemMessage(content=system_prompt),
        *history,
        HumanMessage(content=dish_name),
    ]

    sep = "=" * 60
    history_block = "".join(
        f"[{msg.__class__.__name__.replace('Message', '').upper()}]\n{msg.content}\n{sep}\n"
        for msg in history
    )
    if not private:
        logger.debug(
            "stream_recipe PROMPT\n{sep}\n[SYSTEM]\n{system}\n{sep}\n{history}[USER]\n{user}\n{sep}",
            sep=sep,
            system=system_prompt,
            history=history_block,
            user=dish_name,
        )

    token_count = 0
    chunks = ""
    if option.provider == "anthropic":
        # Imported here so other providers don't need the anthropic package installed
        from .providers.claude import stream_claude
        chunk_stream = stream_claude(option.model_id, system_prompt, history, dish_name)
    else:
        model = llm if option.provider == "azure" else langchain_model(option.provider, option.model_id)
        chunk_stream = (model | _parser).stream(messages)

    try:
        for chunk in chunk_stream:
            token_count += 1
            chunks += chunk
            yield chunk
        logger.success(
            "stream_recipe DONE  | dish={!r} tokens_streamed={}",
            shown, token_count,
        )
        if not private:
            logger.debug("stream_recipe FINAL OUTPUT\n{sep}\n{output}\n{sep}", sep=sep, output=chunks)
    except Exception:
        logger.exception("stream_recipe ERROR | dish={!r}", shown)
        raise
