import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryFile
from typing import IO, Any

import psycopg
from django.conf import settings
from psycopg import sql

DUMP_ROOT = settings.BASE_DIR / "dumps"
MANIFEST_FILE = "manifest.json"
DUMP_FILE = "content.dump"
MOVEMENTS_FILE = "stock_movements.csv"
VOUCHERS_FILE = "vouchers.csv"
REVIEWS_FILE = "reviews.csv"
ORIGINALS_FILE = "originals.json"

CURRENT = settings.DATABASES["default"]["NAME"]
INCOMING = f"{CURRENT}_incoming"
PREVIOUS = f"{CURRENT}_previous"
SPARE = f"{CURRENT}_spare"

CHUNK_BYTES = 64 * 1024
SSH_FAILED = 255
NO_PROJECT, NO_RSYNC, NO_COMMAND = 3, 4, 5
RSYNC_VANISHED = 24
SWAP_ATTEMPTS = 5
RSYNC_PROGRESS = re.compile(
    rb"(?P<speed>\S+/s).*xfr#(?P<sent>\d+), to-chk=(?P<left>\d+)/(?P<total>\d+)"
)
RESTORE_ITEM = re.compile(r"pg_restore: (creating|processing data for|executing) (.+)")


class PullError(Exception):
    """A step of a pull failed; the message is meant for the person running it."""


class Server:
    """The installation to pull from, reached over one SSH connection.

    connect opens the connection, which may ask for a passphrase on the terminal;
    the other methods share it and never ask anything. Call close at the end.
    """

    def __init__(self, *, host: str, path: str, folder: Path) -> None:
        """Remember where the server is.

        Args:
            host: Destination as ssh takes it, such as sammy@192.0.2.1.
            path: The project's folder there.
            folder: Private local folder for the connection's socket. Its path
                must be short, since a socket's may have about 100 characters.
        """
        self.host = host
        self.path = path
        self.options = [
            "-o",
            "ControlMaster=auto",
            "-o",
            f"ControlPath={folder / 'ssh'}",
            "-o",
            "ControlPersist=60",
            "-o",
            "ServerAliveInterval=15",
            "-o",
            "ServerAliveCountMax=4",
        ]

    def close(self) -> None:
        """Close the connection, if one is open."""
        subprocess.run(
            ["ssh", *self.options, "-O", "exit", "--", self.host],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
        )

    def connect(self, *, media: bool) -> None:
        """Open the connection and check that the server can be pulled from.

        Args:
            media: Whether copy_media will be called, which needs rsync there.

        Raises:
            PullError: when ssh cannot sign in, or the project, its dump_content
                command or rsync is missing there.
        """
        checks = (
            f"cd {shlex.quote(self.path)} 2>/dev/null || exit {NO_PROJECT}; "
            "test -f transfer/management/commands/dump_content.py "
            f"|| exit {NO_COMMAND}"
        )
        if media:
            checks += f"; command -v rsync >/dev/null || exit {NO_RSYNC}"
        code = subprocess.run(
            ["ssh", *self.options, "--", self.host, checks],
            stdin=subprocess.DEVNULL,
            check=False,
        ).returncode
        reasons = {
            SSH_FAILED: f"ssh could not sign in to {self.host}.",
            NO_PROJECT: f"{self.path} does not exist on {self.host}; "
            "set TRANSFER_SSH_PATH in .env.",
            NO_RSYNC: f"rsync is not installed on {self.host}; "
            "run there: sudo apt install rsync",
            NO_COMMAND: f"{self.host} runs code without dump_content; deploy first.",
        }
        if code:
            raise PullError(reasons.get(code, f"The check there ended with {code}."))

    def download_dump(
        self, *, target: Path, on_progress: Callable[[int, int], None]
    ) -> int:
        """Have the server dump its content and save it as target.

        target is replaced only once the whole file has arrived.

        Args:
            target: File to write.
            on_progress: Called with the bytes received and the file's size.

        Returns:
            The size in bytes.

        Raises:
            PullError: when the dump fails there or the connection breaks.
        """
        command = (
            f"cd {shlex.quote(self.path)} && "
            "exec .venv/bin/python manage.py dump_content"
        )
        part = target.with_name(f"{target.name}.part")
        arguments = ["ssh", *self.options, "-o", "BatchMode=yes", "--", self.host]
        try:
            with (
                _running([*arguments, command], step="The dump") as source,
                part.open("wb") as file,
            ):
                part.chmod(0o600)
                header = source.readline(CHUNK_BYTES).strip()
                size = int(header) if header.isdigit() else -1
                received = 0
                while size >= 0 and (chunk := source.read(CHUNK_BYTES)):
                    file.write(chunk)
                    received += len(chunk)
                    on_progress(received, size)
            if size < 0:
                raise PullError(
                    f"The server answered {header.decode(errors='replace')!r} instead "
                    "of a dump; its shell may print a greeting."
                )
            if received != size:
                raise PullError(f"The dump stopped after {received} of {size} bytes.")
            part.replace(target)
        finally:
            part.unlink(missing_ok=True)
        return size

    def copy_media(
        self, *, target: Path, on_progress: Callable[[int, int, str], None]
    ) -> tuple[int, bool]:
        """Copy the server's media files that are missing or different in target.

        Nothing in target is deleted.

        Args:
            target: Local media folder.
            on_progress: Called with the files looked at, their total and the
                speed, whenever a file has arrived.

        Returns:
            How many files were copied, and whether all could be: False when some
            were deleted on the server in the meantime.

        Raises:
            PullError: when rsync is missing here or fails.
        """
        target.mkdir(parents=True, exist_ok=True)
        command = [
            "rsync",
            "--recursive",
            "--links",
            "--times",
            "--no-inc-recursive",
            "--info=progress2",
            "--exclude=*.part",
            f"--rsh={shlex.join(['ssh', *self.options, '-o', 'BatchMode=yes'])}",
            f"{self.host}:{self.path}/media/",
            f"{target}/",
        ]
        copied = 0
        with _running(
            command, step="Copying the photos", accept=(RSYNC_VANISHED,)
        ) as source:
            for line in _split_lines(source):
                if found := RSYNC_PROGRESS.search(line):
                    copied = int(found["sent"])
                    total = int(found["total"])
                    on_progress(
                        total - int(found["left"]), total, found["speed"].decode()
                    )
            code = source.code()
        return copied, code != RSYNC_VANISHED


class _Output:
    """The standard output of a running command, and its exit code once it ended."""

    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self._process = process
        stream = process.stdout
        assert stream is not None
        self._stream: IO[bytes] = stream
        self.read = stream.read
        self.readline = stream.readline

    def read_some(self) -> bytes:
        """Return what has arrived, waiting only while there is nothing."""
        return os.read(self._stream.fileno(), CHUNK_BYTES)

    def code(self) -> int:
        """Wait for the command to end and return its exit code."""
        return self._process.wait()


@contextmanager
def _running(
    command: list[str],
    *,
    step: str,
    stdin: IO[bytes] | None = None,
    accept: tuple[int, ...] = (),
    environment: dict[str, str] | None = None,
    merge: bool = False,
) -> Generator[_Output]:
    """Run a command and give its standard output; stop it when the block fails.

    Args:
        command: Program and arguments.
        step: What failed, to start an error message with.
        stdin: File the command reads; it gets an empty input without one.
        accept: Exit codes besides 0 that are no failure.
        environment: Variables to add to this process's own.
        merge: Give standard error together with standard output.

    Raises:
        PullError: when the program is missing or ends with another exit code; the
            message carries what it wrote to standard error.
    """
    with TemporaryFile() as errors:
        try:
            process = subprocess.Popen(
                command,
                stdin=stdin or subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT if merge else errors,
                cwd=settings.BASE_DIR,
                env=os.environ | {"LC_ALL": "C.UTF-8"} | (environment or {}),
            )
        except FileNotFoundError as exc:
            raise PullError(f"{command[0]} is not installed here.") from exc
        try:
            yield _Output(process)
            code = process.wait()
        except BaseException:
            process.kill()
            process.wait()
            raise
        if code not in (0, *accept):
            errors.seek(0)
            detail = errors.read().decode(errors="replace").strip()
            raise PullError(
                f"{step} failed ({command[0]} ended with {code})."
                + (f"\n{detail}" if detail else "")
            )


def _split_lines(source: _Output) -> Iterator[bytes]:
    """Yield the lines of an output whose progress lines end with a return."""
    rest = b""
    while chunk := source.read_some():
        *lines, rest = re.split(rb"[\r\n]", rest + chunk)
        yield from lines
    if rest:
        yield rest


def check_programs(*names: str) -> None:
    """Check that programs are installed on this machine.

    Raises:
        PullError: naming the ones that are missing.
    """
    missing = [name for name in names if shutil.which(name) is None]
    if missing:
        raise PullError(f"Install {' and '.join(missing)} on this machine first.")


def check_database() -> None:
    """Check that the compose database runs and can restore a dump.

    Raises:
        PullError: when it does not.
    """
    ready = subprocess.run(
        [*_in_database(), "pg_restore", "--version"],
        cwd=settings.BASE_DIR,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
    )
    if ready.returncode:
        raise PullError("The development database is not running; start it: make up")


def restore_dump(*, path: Path, on_progress: Callable[[int, int, str], None]) -> None:
    """Restore a dump into a new, empty INCOMING database.

    Args:
        path: File made by pg_dump in its custom format.
        on_progress: Called with the objects restored, their total and what the
            last one was.

    Raises:
        PullError: when PostgreSQL refuses any part of the dump.
    """
    drop_database(INCOMING)
    with _administration() as connection:
        connection.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(
                sql.Identifier(INCOMING)
            )
        )
    command = [*_in_database(), "pg_restore"]
    with (
        path.open("rb") as file,
        _running([*command, "--list"], step="Reading the dump", stdin=file) as source,
    ):
        listed = source.read().decode().splitlines()
    total = sum(1 for line in listed if line and not line.startswith(";"))
    command += [
        f"--username={settings.DATABASES['default']['USER']}",
        f"--dbname={INCOMING}",
        "--no-owner",
        "--no-privileges",
        "--exit-on-error",
        "--verbose",
    ]
    done = 0
    other: list[str] = []
    try:
        with (
            path.open("rb") as file,
            _running(command, step="The restore", stdin=file, merge=True) as source,
        ):
            for line in _split_lines(source):
                text = line.decode(errors="replace")
                if found := RESTORE_ITEM.match(text):
                    done += 1
                    on_progress(min(done, total), total, found[2])
                elif "error" in text or other:
                    other.append(text)
    except PullError as exc:
        raise PullError("\n".join([str(exc), *other])) from exc


def finish_restore(*, folder: Path, on_line: Callable[[str], None]) -> None:
    """Run finish_content_load on the INCOMING database, in its own process.

    Args:
        folder: Unpacked dump.
        on_line: Called with each line the command prints.

    Raises:
        PullError: when the command fails.
    """
    lines: list[str] = []
    command = [sys.executable, "manage.py", "finish_content_load", str(folder)]
    try:
        with _running(
            command,
            step="Finishing the database",
            environment={"DJANGO_DB_NAME": INCOMING, "PYTHONUNBUFFERED": "1"},
            merge=True,
        ) as source:
            for line in _split_lines(source):
                if text := line.decode(errors="replace").rstrip():
                    lines.append(text)
                    on_line(text)
    except PullError as exc:
        raise PullError("\n".join([str(exc), *lines[-15:]])) from exc


def swap_in(*, pulled_at: datetime) -> None:
    """Put the INCOMING database in place of the current one, kept as PREVIOUS.

    Either every rename happens or none does. The PREVIOUS database of an earlier
    pull is deleted.

    Args:
        pulled_at: Kept with the database, for get_pulled_at.

    Raises:
        PullError: when other programs keep the databases busy.
    """
    drop_database(SPARE)
    with _administration() as connection:
        connection.execute(
            sql.SQL("COMMENT ON DATABASE {} IS {}").format(
                sql.Identifier(INCOMING), sql.Literal(pulled_at.isoformat())
            )
        )
    renames = [(CURRENT, PREVIOUS), (INCOMING, CURRENT)]
    if database_exists(PREVIOUS):
        renames.insert(0, (PREVIOUS, SPARE))
    _rename(renames)
    drop_database(SPARE)


def swap_back() -> None:
    """Exchange the current database and PREVIOUS.

    Raises:
        PullError: when there is no PREVIOUS, or other programs keep the databases
            busy.
    """
    if not database_exists(PREVIOUS):
        raise PullError("There is no earlier database to go back to.")
    drop_database(SPARE)
    _rename([(CURRENT, SPARE), (PREVIOUS, CURRENT), (SPARE, PREVIOUS)])


def get_pulled_at() -> datetime | None:
    """Return when the current database was pulled; None for one that was not."""
    with _administration() as connection:
        row = connection.execute(
            "SELECT shobj_description(oid, 'pg_database') FROM pg_database "
            "WHERE datname = %s",
            [CURRENT],
        ).fetchone()
    try:
        return datetime.fromisoformat(row[0]) if row and row[0] else None
    except ValueError:
        return None


def database_exists(name: str) -> bool:
    """Return whether the development server has a database with the name."""
    with _administration() as connection:
        query = "SELECT 1 FROM pg_database WHERE datname = %s"
        return connection.execute(query, [name]).fetchone() is not None


def drop_database(name: str) -> None:
    """Delete a database and whatever is connected to it; nothing when it is gone."""
    with _administration() as connection:
        connection.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                sql.Identifier(name)
            )
        )


def _rename(renames: list[tuple[str, str]]) -> None:
    """Rename databases in one transaction, closing the connections to them.

    A program with a connection pool may connect again before the rename, so it is
    tried SWAP_ATTEMPTS times.
    """
    names = [old for old, _ in renames]
    with _administration() as connection:
        for attempt in range(1, SWAP_ATTEMPTS + 1):
            try:
                with connection.transaction():
                    connection.execute(
                        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        "WHERE datname = ANY(%s) AND pid <> pg_backend_pid()",
                        [names],
                    )
                    for old, new in renames:
                        connection.execute(
                            sql.SQL("ALTER DATABASE {} RENAME TO {}").format(
                                sql.Identifier(old), sql.Identifier(new)
                            )
                        )
                return
            except psycopg.errors.ObjectInUse as exc:
                if attempt == SWAP_ATTEMPTS:
                    raise PullError(
                        "Another program keeps connecting to the database; stop "
                        "runserver and the worker and try again."
                    ) from exc
                time.sleep(attempt / 2)


def _administration() -> psycopg.Connection[Any]:
    """Connect to the server's own database, from which others can be renamed."""
    database = settings.DATABASES["default"]
    try:
        return psycopg.connect(
            dbname="postgres",
            host=database["HOST"],
            port=database["PORT"],
            user=database["USER"],
            password=database["PASSWORD"],
            connect_timeout=10,
            autocommit=True,
        )
    except psycopg.OperationalError as exc:
        raise PullError(f"The development database cannot be reached: {exc}") from exc


def _in_database() -> list[str]:
    """Return the start of a command that runs in the compose database container."""
    return ["docker", "compose", "exec", "-T", "db"]
