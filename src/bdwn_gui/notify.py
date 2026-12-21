"""Desktop notifications of the bdwn desktop client, best effort.

A backup takes minutes, so the window is rarely the one in front when the run
ends: its start and its end are announced to the notification daemon of the
session over D-Bus (org.freedesktop.Notifications).

Nothing here is allowed to break the application. bdwn-gui runs on a
workstation, where a notification daemon is the rule, but there is none in a
bare X session, in a session whose bus could not be reached, or on the servers
where the bdwn command line tool lives: every failure is reported once on
stderr and the GUI carries on exactly as before. A notification is a
convenience, never a result.

The application runs as root through pkexec, which wipes
DBUS_SESSION_BUS_ADDRESS from the environment; the /usr/bin/bdwn-gui wrapper
hands the address of the user's session bus back, so Gio.BusType.SESSION
resolves to the bus of the session that asked for the application. Without that
variable there is no bus to talk to and notifications are skipped.
"""

from os import environ
from sys import stderr

from gi.repository import Gio, GLib

# The specification uses the same string for the bus name and the interface.
_NAME = "org.freedesktop.Notifications"
_PATH = "/org/freedesktop/Notifications"

# Application name and icon shown by the notification daemon. The desktop-entry
# hint points it at our .desktop file, which is where a modern daemon takes the
# display name and the icon from.
_APP_NAME = "BackDown"
_ICON = "drive-harddisk"
_DESKTOP_ENTRY = "bdwn-gui"

# Urgency hint of the specification: 0 low, 1 normal, 2 critical.
_URGENCY_NORMAL = 1
_URGENCY_CRITICAL = 2
# Milliseconds before the notification is dismissed; -1 leaves it to the daemon,
# which keeps a critical one until it is acted upon.
_EXPIRE_MS = -1
# A notification daemon answers in milliseconds. This only bounds a daemon that
# accepted the call and never replied; the call itself is asynchronous, so the
# GTK main loop is not waiting on it either way.
_CALL_TIMEOUT_MS = 5000


class Notifier:
    """Sends notifications to the session daemon, replacing the previous one.

    The daemon returns an id for every notification it accepted; passing it
    back as replaces_id turns 'backup started' into 'backup finished' in place,
    rather than stacking two bubbles for one run.
    """

    def __init__(self) -> None:
        self._bus: Gio.DBusConnection | None = None
        self._looked_up = False
        self._warned = False
        self._last_id = 0

    def send(self, summary: str, body: str = "", critical: bool = False) -> None:
        """Show a notification, replacing the one sent before it."""
        bus = self._connection()
        if bus is None:
            return
        hints = {
            "desktop-entry": GLib.Variant("s", _DESKTOP_ENTRY),
            "urgency": GLib.Variant("y", _URGENCY_CRITICAL if critical else _URGENCY_NORMAL),
        }
        args = GLib.Variant(
            "(susssasa{sv}i)",
            (_APP_NAME, self._last_id, _ICON, summary, body, [], hints, _EXPIRE_MS),
        )
        try:
            bus.call(
                _NAME,
                _PATH,
                _NAME,
                "Notify",
                args,
                GLib.VariantType("(u)"),
                Gio.DBusCallFlags.NONE,
                _CALL_TIMEOUT_MS,
                None,
                self._on_reply,
            )
        except GLib.Error as exc:
            self._warn(f"notification refused ({exc.message})")

    def _connection(self) -> Gio.DBusConnection | None:
        """The session bus, looked up once, or None when there is none.

        The address is checked first: without it GDBus would try to autolaunch
        a bus of its own, which on a root process would be a bus nobody reads.
        """
        if self._looked_up:
            return self._bus
        self._looked_up = True
        if not environ.get("DBUS_SESSION_BUS_ADDRESS"):
            self._warn("no session bus address, desktop notifications disabled")
            return None
        try:
            self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error as exc:
            self._warn(f"session bus unreachable, desktop notifications disabled ({exc.message})")
        return self._bus

    def _on_reply(self, bus: Gio.DBusConnection, result: Gio.AsyncResult, *_args: object) -> None:
        """Keep the id the daemon gave, so the next notification replaces it."""
        try:
            reply = bus.call_finish(result)
        except GLib.Error as exc:
            # No daemon on the bus, or one that refused the call. Not an error
            # of the backup, so it is said once and forgotten.
            self._warn(f"notification not shown ({exc.message})")
            return
        self._last_id = reply.unpack()[0]

    def _warn(self, message: str) -> None:
        """Report the first failure only, so a broken daemon cannot flood."""
        if self._warned:
            return
        self._warned = True
        stderr.write(f"bdwn-gui: {message}\n")


_NOTIFIER = Notifier()


def notify(summary: str, body: str = "", critical: bool = False) -> None:
    """Send a desktop notification. Never raises, whatever the session holds."""
    try:
        _NOTIFIER.send(summary, body, critical=critical)
    except Exception as exc:  # pylint: disable=broad-except
        # Belt and braces: a notification is never worth losing a backup over.
        stderr.write(f"bdwn-gui: desktop notification failed ({exc})\n")
