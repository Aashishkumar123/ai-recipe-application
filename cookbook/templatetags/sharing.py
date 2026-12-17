from django import template
from django.utils.safestring import mark_safe

from cookbook.sharing import photo_url, safe_recipe_html

register = template.Library()


@register.filter
def safe_recipe(html):
    """Saved recipe/bot HTML made safe for pages other people open."""
    return mark_safe(safe_recipe_html(html))  # noqa: S308 — sanitized just above


@register.filter
def photo_width(url, width):
    """A recipe photo URL at this width (Unsplash photos are cached as small thumbnails)."""
    return photo_url(url, int(width))
