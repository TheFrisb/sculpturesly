from django import template
from django.forms import BaseForm, BoundField

register = template.Library()


@register.filter
def bound(form: BaseForm | None, name: str) -> BoundField | None:
    """Return the form's field called name, bound to its value and errors.

    Use in a partial that draws its own input, as {{ form|bound:name }} after
    {% load forms %}; None when the page has no form or the form no such field,
    so the partial still serves pages that are not wired to a form.
    """
    if not isinstance(form, BaseForm) or name not in form.fields:
        return None
    return form[name]
