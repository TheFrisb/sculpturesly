from collections.abc import Sequence
from pathlib import Path
from typing import Any, ClassVar

from django.core.exceptions import ValidationError
from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.db import models, transaction
from django.utils.text import capfirst, slugify

from common.slugs import find_by_slug, find_moved, remember_slug

BOOLEAN_ANSWERS = {"y": "True", "yes": "True", "n": "False", "no": "False"}


def attach_file(*, instance: models.Model, path: Path, field: str = "image") -> None:
    """Store a file from disk in the instance's file field without saving the row."""
    with path.open("rb") as source:
        getattr(instance, field).save(path.name, File(source), save=False)


class PromptedCreateCommand(BaseCommand):
    """Management command base that prompts for a model's fields and saves one row.

    Each answer is cleaned by its model field and asked again until valid; a foreign key
    is answered with the related row's slug, a boolean with y or n, and Enter accepts
    the default shown in brackets. A slug defaults to the slugified name answer.
    """

    model: type[models.Model]
    fields: tuple[str, ...]
    hints: ClassVar[dict[str, str]] = {}

    def handle(self, *args: Any, **options: Any) -> None:
        model_fields = {field.name: field for field in self.model._meta.fields}
        values = {}
        try:
            for name in self.fields:
                values[name] = self._ask(field=model_fields[name], values=values)
        except (EOFError, KeyboardInterrupt):
            self.stdout.write("")
            raise CommandError("Cancelled; nothing was saved.") from None
        instance = self.model(**values)
        try:
            instance.full_clean()
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages)) from exc
        instance.save()
        self.stdout.write(
            self.style.SUCCESS(
                f"Created {self.model._meta.verbose_name} {instance} "
                f"(id {instance.pk})."
            )
        )

    def _ask(self, *, field: models.Field, values: dict[str, Any]) -> Any:
        """Prompt for the field until the answer is valid; return the clean value."""
        options = self._options(field=field)
        if isinstance(field, models.ForeignKey) and not options:
            raise CommandError(f"Create a {field.verbose_name} first.")
        default = self._default(field=field, values=values, options=options)
        prompt = self._prompt(field=field, default=default, options=options)
        while True:
            answer = input(prompt).strip() or default
            try:
                return self._clean(field=field, answer=answer)
            except ValidationError as exc:
                self.stderr.write(" ".join(exc.messages))

    def _options(self, *, field: models.Field) -> list[str]:
        """Return the related rows' slugs or the field's choice values, else nothing."""
        if isinstance(field, models.ForeignKey):
            slugs = field.related_model.objects.values_list("slug", flat=True)
            return list(slugs)
        return [str(value) for value, _ in field.flatchoices]

    def _default(
        self, *, field: models.Field, values: dict[str, Any], options: list[str]
    ) -> str:
        """Return the field default, a slug of the name answer or the only option."""
        if field.has_default():
            return str(field.get_default())
        if isinstance(field, models.SlugField) and values.get("name"):
            return slugify(values["name"])
        return options[0] if len(options) == 1 else ""

    def _prompt(self, *, field: models.Field, default: str, options: list[str]) -> str:
        """Build the "Label (hint) [default]: " text for the field."""
        prompt = capfirst(field.verbose_name)
        hints = [self.hints.get(field.name, ""), ", ".join(options)]
        if field.blank and not default:
            hints.append("optional")
        if hint := "; ".join(filter(None, hints)):
            prompt += f" ({hint})"
        if isinstance(field, models.BooleanField):
            default = "Y/n" if default == "True" else "y/N"
        return f"{prompt} [{default}]: " if default else f"{prompt}: "

    def _clean(self, *, field: models.Field, answer: str) -> Any:
        """Convert the answer through the model field; a relation becomes its row.

        Raises:
            ValidationError: required, not_found, unique or any field validator code.
        """
        if not answer and not field.blank:
            raise ValidationError("This field is required.", code="required")
        if isinstance(field, models.ForeignKey):
            related = field.related_model.objects.filter(slug=answer).first()
            if related is None:
                raise ValidationError(
                    "No %(name)s has the slug %(slug)s.",
                    code="not_found",
                    params={"name": field.verbose_name, "slug": answer},
                )
            return related
        if isinstance(field, models.BooleanField):
            answer = BOOLEAN_ANSWERS.get(answer.lower(), answer)
        value = field.clean(answer, None)
        if field.unique and self.model.objects.filter(**{field.name: value}).exists():
            raise ValidationError(
                "%(label)s %(value)s already exists.",
                code="unique",
                params={"label": capfirst(field.verbose_name), "value": value},
            )
        return value


def get_seeded[T: models.Model](model: type[T], *, slug: str, **lookup: str) -> T:
    """Return the row of model with a slug that a seed file names, now or before.

    Raises:
        CommandError: when there is no such row.
    """
    row = find_by_slug(rows=model._default_manager.filter(**lookup), slug=slug)
    if row is None:
        raise CommandError(
            f"There is no {model._meta.verbose_name} {slug}; run the seed commands in "
            "their order. Nothing was saved."
        )
    return row


def find_seeded[T: models.Model](model: type[T], *, slug: str | None) -> T | None:
    """Return what get_seeded does, or None when the seed file names no row."""
    return get_seeded(model, slug=slug) if slug else None


def find_seeded_page[T: models.Model](
    *, model: type[T], slug: str, former_slugs: Sequence[str] = ()
) -> T | None:
    """Return the page that a row of a seed file describes, or None for a new one.

    Args:
        slug: The slug that the file gives the page.
        former_slugs: Those that the file gave it before.

    Raises:
        CommandError: when the page still has a former slug and another one has the
            new slug already.
    """
    rows: models.QuerySet[Any] = model._default_manager.all()
    page = find_by_slug(rows=rows, slug=slug)
    waiting = rows.filter(slug__in=former_slugs).first()
    if page is not None and waiting is not None and page.pk != waiting.pk:
        raise CommandError(
            f"There are two of one {model._meta.verbose_name}, {waiting.slug} and "
            f"{page.slug}. Delete the one that is new; nothing was saved."
        )
    moved = (find_moved(rows=rows, slug=former) for former in former_slugs)
    return page or waiting or next((row for row in moved if row is not None), None)


def rename_seeded_page(*, page: Any, slug: str, former_slugs: Sequence[str]) -> bool:
    """Give a page that has a former slug of its seed row the new one, and redirect.

    A page that got another slug in the admin since keeps it.

    Returns:
        Whether the slug changed.
    """
    old_slug = page.slug
    if old_slug == slug or old_slug not in former_slugs:
        return False
    with transaction.atomic():
        page.slug = slug
        page.save(update_fields=["slug", "last_updated_at"])
        remember_slug(row=page, old_slug=old_slug)
    return True
