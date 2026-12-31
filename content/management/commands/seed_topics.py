from typing import Any

from django.core.management.base import BaseCommand

from content.management.commands._topics import settle_topics


class Command(BaseCommand):
    help = (
        "Create the topics of the Journal that content/seed/topics.json lists and that "
        "are missing. One that still has a former slug and the name of the file gets "
        "the new slug, and the old address redirects. Texts that somebody has written "
        "stay. It can run again."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        said = settle_topics()
        for line in said or ["Every topic is as the file says."]:
            self.stdout.write(self.style.SUCCESS(line))
