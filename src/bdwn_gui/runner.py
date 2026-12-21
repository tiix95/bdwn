"""Driving /usr/bin/bdwn and the systemd timer.

Everything the GUI does to the repository goes through the installed bdwn
script, never through restic directly: bdwn holds the repository settings and
applies the privilege drop of the SFTP connection. Short commands are run to
completion and their stdout returned; a backup, a check or a restore is a
Command whose merged output the GUI streams from a worker thread.

Listing a snapshot uses 'bdwn restic ... --json', the passthrough subcommand,
because the human readable output of 'bdwn list' is not meant to be parsed.
"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from json import JSONDecodeError, loads
from pathlib import Path
from subprocess import PIPE, STDOUT, Popen, TimeoutExpired, run as run_process

BDWN = Path("/usr/bin/bdwn")

_SYSTEMCTL = "systemctl"
_TIMER = "bdwn.timer"
# Seconds given to a terminated command before it is killed.
_GRACE = 5.0


class CommandError(Exception):
    """A bdwn invocation that failed."""

    def __init__(self, command: str, returncode: int, output: str) -> None:
        self.returncode = returncode
        self.output = output.strip()
        # The output is part of the message: it is what the GUI shows the user.
        detail = f"\n{self.output}" if self.output else ""
        super().__init__(f"{command} failed (exit {returncode}){detail}")


@dataclass(frozen=True)
class Snapshot:
    """One snapshot of the restic repository."""

    short_id: str
    time: datetime
    hostname: str
    paths: tuple[str, ...]
    tags: tuple[str, ...]
    size: int | None


@dataclass(frozen=True)
class Entry:
    """One file or directory held by a snapshot."""

    path: str
    name: str
    is_dir: bool
    size: int
    mtime: datetime | None


class Command:
    """A running bdwn invocation whose merged output is read line by line.

    Started by the constructor; the caller iterates lines() from a worker
    thread, so the GTK main loop is never blocked.
    """

    def __init__(self, args: Sequence[str]) -> None:
        self.command = " ".join([BDWN.name, *args])
        try:
            # pylint: disable=consider-using-with
            # The process outlives the constructor on purpose: it is stopped by
            # stop() or awaited by wait().
            self._process = Popen(
                [str(BDWN), *args],
                stdout=PIPE,
                stderr=STDOUT,
                text=True,
                bufsize=1,
            )
        except OSError as exc:
            raise CommandError(self.command, -1, str(exc)) from exc

    def lines(self) -> Iterator[str]:
        """Yield the merged stdout and stderr, one line at a time, until the
        command closes them. The newline is stripped; restic progress updates
        arrive as their own lines (a carriage return counts as a newline).
        """
        stream = self._process.stdout
        if stream is None:
            return
        with stream:
            for line in stream:
                yield line.rstrip("\r\n")
        self._process.wait()

    def wait(self) -> int:
        """Wait for the command and return its exit status."""
        return self._process.wait()

    def stop(self) -> None:
        """Ask the command to stop, and kill it if it lingers."""
        if self._process.poll() is not None:
            return
        self._process.terminate()
        try:
            self._process.wait(timeout=_GRACE)
        except TimeoutExpired:
            self._process.kill()
            self._process.wait()

    @property
    def returncode(self) -> int | None:
        """Exit status, or None while the command is still running."""
        return self._process.poll()


def _run(argv: Sequence[str], timeout: float | None) -> str:
    """Run a command to completion and return its stdout."""
    command = " ".join(argv)
    try:
        done = run_process(
            list(argv), stdout=PIPE, stderr=PIPE, text=True, timeout=timeout, check=False
        )
    except TimeoutExpired as exc:
        raise CommandError(command, -1, f"no answer after {timeout} seconds") from exc
    except OSError as exc:
        raise CommandError(command, -1, str(exc)) from exc
    if done.returncode != 0:
        raise CommandError(command, done.returncode, f"{done.stdout}{done.stderr}")
    return done.stdout


def run(args: Sequence[str], *, timeout: float | None = 120.0) -> str:
    """Run a short bdwn command, return its stdout, raise on a non-zero exit."""
    return _run([str(BDWN), *args], timeout)


def _objects(text: str) -> list[dict]:
    """Decode restic's JSON output, be it one array or one object per line.

    A line that is not valid JSON is skipped: restic prints warnings on
    stdout, and they must not make a listing fail.
    """
    # 'restic snapshots --json' prints one array, which a warning may precede.
    start, end = text.find("["), text.rfind("]")
    if 0 <= start < end:
        try:
            data = loads(text[start:end + 1])
        except JSONDecodeError:
            data = None
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
    # 'restic ls --json' prints one object per line.
    found = []
    for line in text.splitlines():
        try:
            item = loads(line)
        except JSONDecodeError:
            continue
        if isinstance(item, dict):
            found.append(item)
    return found


def _time(value: object) -> datetime | None:
    """Parse one of restic's RFC3339 timestamps, as local time."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.astimezone() if parsed.tzinfo else parsed


def _size(item: dict) -> int | None:
    """The size restic reports in a snapshot summary, when it reports one."""
    summary = item.get("summary")
    if not isinstance(summary, dict):
        return None
    total = summary.get("total_bytes_processed")
    return int(total) if isinstance(total, (int, float)) else None


def _strings(value: object) -> tuple[str, ...]:
    """A JSON list of strings, tolerating a missing or malformed field."""
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, str))


def snapshots() -> list[Snapshot]:
    """Snapshots held by the repository, newest first."""
    found = [
        Snapshot(
            short_id=str(item.get("short_id") or item.get("id", ""))[:8],
            time=_time(item.get("time")) or datetime.fromtimestamp(0).astimezone(),
            hostname=str(item.get("hostname", "")),
            paths=_strings(item.get("paths")),
            tags=_strings(item.get("tags")),
            size=_size(item),
        )
        for item in _objects(run(["restic", "snapshots", "--json"]))
        if item.get("id") or item.get("short_id")
    ]
    return sorted(found, key=lambda snapshot: snapshot.time, reverse=True)


def entries(snapshot_id: str, path: str) -> list[Entry]:
    """Direct children of path inside a snapshot, directories first.

    The top level of a snapshot is deliberately NOT read with this function:
    use Snapshot.paths as the roots, because 'restic ls <snapshot> /' walks
    the whole snapshot. restic has no depth option either, so it lists the
    subtree of path recursively and everything below the direct children is
    dropped here.
    """
    output = run(["restic", "ls", snapshot_id, path, "--json"], timeout=300.0)
    prefix = f"{path.rstrip('/')}/"
    found = []
    for item in _objects(output):
        # The first object is the snapshot header: it carries no path.
        node = item.get("path")
        if not isinstance(node, str) or not node.startswith(prefix):
            continue
        name = node[len(prefix):]
        if not name or "/" in name:
            continue
        size = item.get("size")
        found.append(
            Entry(
                path=node,
                name=name,
                is_dir=item.get("type") == "dir",
                size=int(size) if isinstance(size, (int, float)) else 0,
                mtime=_time(item.get("mtime")),
            )
        )
    return sorted(found, key=lambda entry: (not entry.is_dir, entry.name))


def backup() -> Command:
    """Start a backup run."""
    return Command(["backup"])


def check() -> Command:
    """Start a repository integrity check."""
    return Command(["check"])


def restore(snapshot_id: str, target: str, includes: Sequence[str]) -> Command:
    """Start a restore of a snapshot into target.

    includes are the paths to bring back, as restic --include patterns: a
    directory brings back everything below it, and no path at all restores the
    whole snapshot. A path must not contain a space, bdwn splits them on
    whitespace.
    """
    args = ["restore", "--snapshot", snapshot_id, "--target", target, *includes]
    return Command(args)


def timer_enabled() -> bool:
    """Whether bdwn.timer is enabled. Anything else (disabled, static, absent
    unit, no systemd at all) is False.
    """
    try:
        done = run_process(
            [_SYSTEMCTL, "is-enabled", _TIMER],
            stdout=PIPE,
            stderr=STDOUT,
            text=True,
            timeout=15.0,
            check=False,
        )
    except (OSError, TimeoutExpired):
        return False
    return done.stdout.strip() == "enabled"


def timer_next_run() -> str:
    """Text describing the next run of bdwn.timer, "" when systemd does not say.

    systemd gives the next elapse either as a formatted local timestamp or as
    microseconds since the epoch, depending on its version; both are turned
    into something readable, and anything else returns "" rather than a guess.
    """
    try:
        done = run_process(
            [_SYSTEMCTL, "show", _TIMER, "--property=NextElapseUSecRealtime", "--value"],
            stdout=PIPE,
            stderr=PIPE,
            text=True,
            timeout=15.0,
            check=False,
        )
    except (OSError, TimeoutExpired):
        return ""
    value = done.stdout.strip()
    if done.returncode != 0 or value in ("", "0", "n/a", "infinity"):
        return ""
    if value.isdigit():
        return datetime.fromtimestamp(int(value) / 1_000_000).strftime("%Y-%m-%d %H:%M:%S")
    return value


def set_timer(enabled: bool) -> None:
    """Enable and start, or disable and stop, bdwn.timer."""
    action = "enable" if enabled else "disable"
    _run([_SYSTEMCTL, action, "--now", _TIMER], 60.0)
