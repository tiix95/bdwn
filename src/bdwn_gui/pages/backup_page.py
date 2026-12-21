"""Backup page: start a backup or a repository check and watch it run.

The output of 'bdwn backup --verbose' is streamed into the log as it is
produced, which is the whole point of the page: a backup over SFTP takes
minutes and the admin must see it progress.

For the same reason the start and the end of a run are also sent to the
notification daemon of the session: minutes in, the window is rarely the one in
front. The notification is best effort and never fails the run, see
bdwn_gui.notify. A repository check goes through the same code path, so it is
announced the same way.
"""

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk  # noqa: E402  (after require_version)

from bdwn_gui.notify import notify  # noqa: E402
from bdwn_gui.pages import LogView, error_text, toolbar  # noqa: E402
from bdwn_gui.runner import Command, backup, check  # noqa: E402
from bdwn_gui.task import stream  # noqa: E402


class BackupPage(Gtk.Box):
    """One command at a time, its output below the buttons that started it."""

    def __init__(self, on_toast: Callable[[str], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._on_toast = on_toast
        self._command: Command | None = None

        self._banner = Adw.Banner(revealed=False, button_label="Dismiss")
        self._banner.set_use_markup(False)
        self._banner.connect("button-clicked", lambda _b: self._banner.set_revealed(False))
        self.append(self._banner)

        self._backup_button = Gtk.Button(
            child=Adw.ButtonContent(icon_name="folder-download-symbolic", label="Back up now"),
            tooltip_text="Run bdwn backup",
        )
        self._backup_button.add_css_class("suggested-action")
        self._backup_button.connect("clicked", lambda _b: self._start(backup, "bdwn backup"))

        self._check_button = Gtk.Button(
            child=Adw.ButtonContent(icon_name="object-select-symbolic", label="Check repository"),
            tooltip_text="Run bdwn check",
        )
        self._check_button.connect("clicked", lambda _b: self._start(check, "bdwn check"))

        self._stop_button = Gtk.Button(label="Stop", sensitive=False)
        self._stop_button.add_css_class("destructive-action")
        self._stop_button.connect("clicked", lambda _b: self._stop())

        self._spinner = Adw.Spinner(visible=False, valign=Gtk.Align.CENTER)
        self._status = Gtk.Label(label="Idle", xalign=0.0, hexpand=True)
        self._status.add_css_class("dim-label")

        self.append(
            toolbar(
                self._backup_button,
                self._check_button,
                self._spinner,
                self._status,
                self._stop_button,
            )
        )
        self._log = LogView()
        # An empty log is a blank page: say what will fill it.
        self._log.append("Nothing has run yet. The output of the command appears here.")
        self.append(self._log)

    def _start(self, factory: Callable[[], Command], what: str) -> None:
        """Spawn a bdwn command and stream it into the log."""
        if self._command is not None:
            return
        self._log.clear()
        self._log.append(f"Running: {what}")
        try:
            command = factory()
        except Exception as exc:  # pylint: disable=broad-except
            # A missing /usr/bin/bdwn lands here: report it, do not crash.
            self._log.append(error_text(exc))
            self._set_running(False, f"{what} could not be started")
            self._fail(f"{what} could not be started: {error_text(exc)}")
            return
        self._command = command
        self._set_running(True, f"{what} running...")
        self._banner.set_revealed(False)
        notify(f"{what} started", "The output is in the Backup page of BackDown.")
        stream(command, self._log.append, lambda code: self._on_done(what, code))

    def _stop(self) -> None:
        if self._command is not None:
            self._log.append("Stopping...")
            self._command.stop()

    def _on_done(self, what: str, code: int) -> None:
        self._command = None
        if code == 0:
            self._set_running(False, f"{what} finished successfully")
            self._on_toast(f"{what} finished successfully")
            notify(f"{what} finished successfully")
            return
        self._set_running(False, f"{what} failed with exit code {code}")
        self._fail(f"{what} failed with exit code {code}. See the log below.")
        # Critical: a failed backup must stay on screen until it is acted upon.
        notify(f"{what} failed", f"Exit code {code}. See the log in BackDown.", critical=True)

    def _fail(self, message: str) -> None:
        self._banner.set_title(message)
        self._banner.set_revealed(True)

    def _set_running(self, running: bool, status: str) -> None:
        self._backup_button.set_sensitive(not running)
        self._check_button.set_sensitive(not running)
        self._stop_button.set_sensitive(running)
        self._spinner.set_visible(running)
        self._status.set_label(status)
