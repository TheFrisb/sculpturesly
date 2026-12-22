from django import template
from django.template.loader import render_to_string

register = template.Library()


@register.simple_block_tag
def facts(content: str) -> str:
    """Render a ruled row around the fact.html cells between facts and endfacts."""
    return render_to_string("mailer/partials/facts.html", {"content": content})


@register.simple_block_tag
def note(content: str) -> str:
    """Render the small print between note and endnote, centred under the lead."""
    return render_to_string("mailer/partials/note.html", {"content": content})
