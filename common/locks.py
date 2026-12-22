from collections.abc import Generator
from contextlib import contextmanager

from django.db import connection


@contextmanager
def session_lock(*, namespace: int, key: str) -> Generator[None]:
    """Hold a Postgres advisory lock on key outside any transaction.

    Blocks until the lock is free. Postgres releases it if the process dies.

    Args:
        namespace: Number of the kind of work, so that equal keys do not collide.
        key: What is worked on, such as an id.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_lock(%s, hashtext(%s))", [namespace, key])
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_unlock(%s, hashtext(%s))", [namespace, key]
            )


def lock_until_commit(*, namespace: int, key: str) -> None:
    """Take the lock of session_lock for the rest of the current transaction."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(%s, hashtext(%s))", [namespace, key]
        )


def is_locked(*, namespace: int, key: str) -> bool:
    """Tell whether another connection holds the lock right now."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_try_advisory_lock(%s, hashtext(%s))", [namespace, key]
        )
        if not cursor.fetchone()[0]:
            return True
        cursor.execute("SELECT pg_advisory_unlock(%s, hashtext(%s))", [namespace, key])
    return False
