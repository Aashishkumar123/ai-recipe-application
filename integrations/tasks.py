from django.tasks import task


@task
def deliver_recipe_webhook(message_id: int):
    """Send a newly saved recipe / meal plan to the owner's webhook, if they have one."""
    from ai_recipe_app.models import ChatMessage
    from .models import UserIntegrations
    from .services import deliver_webhook, parse_bot_json

    msg = ChatMessage.objects.select_related("chat").filter(pk=message_id).first()
    if not msg:
        return
    integration = (UserIntegrations.objects.select_related("user")
                   .filter(user_id=msg.chat.user_id).exclude(webhook_url="").first())
    if not integration:
        return
    from billing.plans import can
    if not can(integration.user, "integrations"):
        return   # plan no longer includes integrations
    data = parse_bot_json(msg.raw_content)
    if not data or data.get("mode") not in ("recipe", "pantry", "meal_plan"):
        return
    deliver_webhook(integration, f"{data['mode']}.created", {
        "chat_id":    str(msg.chat_id),
        "chat_title": msg.chat.title,
        "created_at": msg.timestamp.isoformat(),
        "content":    data,
    })
