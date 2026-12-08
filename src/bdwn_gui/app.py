"""The Adw.Application of the bdwn desktop client.

The whole client runs as root, launched through pkexec, so there is no
privilege handling here: it either has the rights to read /etc/bdwn/bdwn.conf
and run /usr/bin/bdwn, or every command it starts reports the refusal itself.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio  # noqa: E402  (after require_version)

from bdwn_gui.window import BdwnWindow  # noqa: E402

APPLICATION_ID = "wtf.tiix.bdwn"


class BdwnApplication(Adw.Application):
    """One window, presented again when the application is activated twice."""

    def __init__(self) -> None:
        super().__init__(
            application_id=APPLICATION_ID,
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )
        self._window: BdwnWindow | None = None
        quit_action = Gio.SimpleAction.new("quit")
        quit_action.connect("activate", lambda _action, _param: self.quit())
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<Control>q"])

    def do_activate(self, *_args: object, **_kwargs: object) -> None:
        """Build the window on the first activation, raise it on the next ones."""
        if self._window is None:
            self._window = BdwnWindow(application=self)
        self._window.present()
