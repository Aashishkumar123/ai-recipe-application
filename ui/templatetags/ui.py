from django import template

from ..i18n import translate

register = template.Library()


@register.simple_tag
def t(text, **values):
    """{% t "Save changes" %} · {% t "Hi {name}" name=user.name %} · {% t "Save" as label %}"""
    return translate(str(text), None, **values)


@register.filter(name="t")
def t_filter(text):
    """{{ plan_name|t }} — for text that comes from Python (plan names, labels)."""
    return translate(str(text), None) if text else text


@register.simple_tag
def tn(count, singular, plural, **values):
    """{% tn n "{n} day left" "{n} days left" %}: picks the form, then translates ({n} is filled in)."""
    try:
        n = int(count)
    except (TypeError, ValueError):
        n = 0
    return translate(singular if n == 1 else plural, None, n=count, **values)


@register.simple_tag
def th(text, href="", a_class="", **values):
    """A sentence with simple markup kept in the translation:
    {% th "Leave it first (on your <a>household page</a>)." href=url a_class="underline" %}
    The text and its translations are ours (trusted); filled-in values are escaped. <a> gets href/class."""
    from django.utils.html import conditional_escape, format_html
    from django.utils.safestring import mark_safe

    out = translate(str(text), None)
    safe_values = {k: conditional_escape(v) for k, v in values.items()}
    if safe_values:
        try:
            out = out.format(**safe_values)
        except (KeyError, IndexError, ValueError):
            pass
    if "<a>" in out:
        out = out.replace("<a>", format_html('<a href="{}"{}>', href, format_html(' class="{}"', a_class) if a_class else ""))
    return mark_safe(out)
