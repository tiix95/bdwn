"""Bridge between worker threads and the GTK main loop.

Every call into bdwn_gui.runner blocks: restic over SFTP routinely takes
minutes, and GTK widgets may only be touched from the main thread. These two
helpers are the only place in the GUI where a thread is started, and the worker
never touches a widget: results come back on the main loop through
GLib.idle_add, so the pages keep all their GTK work in the callbacks.
"""

from collections.abc import Callable
from threading import Thread
from typing import Any, TypeVar

from gi.repository import GLib

from bdwn_gui.runner import Command

T = TypeVar("T")


def _deliver(callback: Callable[[Any], None], value: Any) -> bool:
    """Call back on the main loop, once."""
    callback(value)
    return GLib.SOURCE_REMOVE


def run_async(
    work: Callable[[], T],
    on_done: Callable[[T], None],
    on_error: Callable[[Exception], None],
) -> None:
    """Run work in a thread, then call on_done(result) or on_error(exception).

    Both callbacks run on the main loop, so they may touch widgets. No failure
    is swallowed: anything work raises reaches on_error.
    """

    def target() -> None:
        try:
            result = work()
        except Exception as exc:  # pylint: disable=broad-except
            GLib.idle_add(_deliver, on_error, exc)
            return
        GLib.idle_add(_deliver, on_done, result)

    Thread(target=target, daemon=True).start()


def stream(
    command: Command,
    on_line: Callable[[str], None],
    on_done: Callable[[int], None],
) -> Command:
    """Pump the output of a running command into on_line, then on_done(code).

    Returns the command itself, so the caller can stop() it. Both callbacks run
    on the main loop; a failure while reading the output is shown as one more
    line rather than lost.
    """

    def target() -> None:
        try:
            for line in command.lines():
                GLib.idle_add(_deliver, on_line, line)
            code = command.wait()
        except Exception as exc:  # pylint: disable=broad-except
            GLib.idle_add(_deliver, on_line, f"bdwn-gui: {exc}")
            code = command.returncode if command.returncode is not None else 1
        GLib.idle_add(_deliver, on_done, code)

    Thread(target=target, daemon=True).start()
    return command
