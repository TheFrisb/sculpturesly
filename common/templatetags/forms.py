from django import template
from django.forms import BaseForm, BoundField

register = template.Library()


@register.filter
def bound(form: BaseForm | None, name: str) -> BoundField | None:
    """Return the form's field called name, bound to its value and errors."""
    if not isinstance(form, BaseForm) or name not in form.fields:
        return None
    return form[name]
