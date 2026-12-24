import json
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.db import transaction

from catalog.models import (
    AttributeValue,
    Category,
    Collection,
    CollectionGroup,
    SearchEntry,
    SearchWord,
)
from catalog.services import set_search_words
from common.commands import find_seeded, get_seeded

ENTRIES = Path(__file__).resolve().parents[2] / "seed" / "search.json"
PAGES = {"category": Category, "collection": Collection, "group": CollectionGroup}
SIZES = ("size_from_cm", "size_below_cm")
OTHER_KEYS = {*PAGES, *SIZES, "name", "nearest", "words"}

type Row = dict[str, Any]


class Command(BaseCommand):
    help = (
        "Create the search entries as discovery/seed/search.json lists them: what a "
        "visitor means by a word, and the page it opens. Run seed_catalog and "
        "seed_collections first. Entries that already exist are left as they are, "
        "unless --update says otherwise."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--update",
            action="store_true",
            help="Also bring the entries that exist to what the file says: the page "
            "they open, the filters they set and their words in every language. "
            "Entries the file does not list stay.",
        )

    @transaction.atomic
    def handle(self, *args: Any, **options: Any) -> None:
        rows = json.loads(ENTRIES.read_text(encoding="utf-8"))["entries"]
        written = []
        entries = {}
        for row in rows:
            entry, created = SearchEntry.objects.get_or_create(name=row["name"])
            entries[row["name"]] = entry
            if created or options["update"]:
                written.append((entry, row))
        SearchWord.objects.filter(entry__in=[entry for entry, _ in written]).delete()
        for entry, row in written:
            self._fill(entry=entry, row=row)
            entry.nearest.set([entries[name] for name in row.get("nearest", [])])
        self.stdout.write(
            self.style.SUCCESS(f"Search entries written: {len(written)}.")
        )

    def _fill(self, *, entry: SearchEntry, row: Row) -> None:
        """Set the page that an entry opens, the filters it sets and its words."""
        for name, model in PAGES.items():
            setattr(entry, name, find_seeded(model, slug=row.get(name)))
        for name in SIZES:
            setattr(entry, name, row.get(name))
        entry.save()
        entry.values.set(
            get_seeded(AttributeValue, slug=slug, attribute__slug=key)
            for key, slugs in row.items()
            if key not in OTHER_KEYS
            for slug in slugs
        )
        set_search_words(entry=entry, words=row.get("words", {}))
