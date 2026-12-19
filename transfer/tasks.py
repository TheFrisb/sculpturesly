from typing import Any

from django.tasks import task

from transfer import services


@task
def apply_highlights_task(bundle: dict[str, Any]) -> None:
    """Run apply_highlights for a pushed bundle.

    Takes the bundle, not an id, because it is stored nowhere else and names public
    page content only. Errors are stored on the TaskResult and logged by huey.
    """
    services.apply_highlights(bundle=bundle)
