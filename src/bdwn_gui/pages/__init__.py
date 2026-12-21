"""Pieces shared by the four pages of the bdwn desktop client.

LogView is the live command log, used by the Backup page and the Restore page;
human_size, local_time and error_text are the only formatting the pages need,
and choose_folder is the folder chooser both the Configuration page and the
Restore page open.
"""

from collections.abc import Callable
from datetime import datetime

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gio, GLib, Gtk  # noqa: E402  (after require_version)

_UNITS = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")


def human_size(size: int | None) -> str:
    """Binary size with one decimal above the kibibyte: 1536 -> '1.5 KiB'."""
    if size is None:
        return "-"
    value = float(size)
    for unit in _UNITS:
        if value < 1024.0 or unit == _UNITS[-1]:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} {_UNITS[-1]}"


def local_time(moment: datetime | None) -> str:
    """Timestamp in the local timezone, or a dash when there is none."""
    if moment is None:
        return "-"
    return moment.astimezone().strftime("%Y-%m-%d %H:%M")


def markup(text: str) -> str:
    """Escape a plain string for a libadwaita subtitle or description.

    Those labels are parsed as Pango markup whatever the use-markup property of
    the row says, since that one only covers the title. A path, an exclude
    pattern or the output of a failed command would break the parsing, so
    anything coming from outside goes through here.
    """
    return GLib.markup_escape_text(text)


def error_text(exc: Exception) -> str:
    """One line describing a failure, command output included when there is one.

    A CommandError carries the output of the bdwn call, and that output is what
    tells the admin the repository is unreachable or the passphrase is wrong, so
    it is never dropped.
    """
    message = str(exc).strip() or exc.__class__.__name__
    output = str(getattr(exc, "output", "") or "").strip()
    if output and output not in message:
        message = f"{message}: {output}"
    return " ".join(message.split())


def choose_folder(widget: Gtk.Widget, title: str, on_chosen: Callable[[str], None]) -> None:
    """Open a folder chooser on top of the window holding widget.

    on_chosen receives the selected path; a dismissed dialog is not an error.
    """
    root = widget.get_root()
    parent = root if isinstance(root, Gtk.Window) else None

    def finished(dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        path = folder.get_path() if folder is not None else None
        if path:
            on_chosen(path)

    Gtk.FileDialog(title=title).select_folder(parent, None, finished)


def toolbar(*widgets: Gtk.Widget) -> Gtk.Box:
    """A horizontal strip of controls, with the margins every page uses."""
    box = Gtk.Box(
        orientation=Gtk.Orientation.HORIZONTAL,
        spacing=6,
        margin_top=12,
        margin_bottom=6,
        margin_start=12,
        margin_end=12,
    )
    for widget in widgets:
        box.append(widget)
    return box


class LogView(Gtk.ScrolledWindow):
    """Read-only monospace log, fed line by line while a command runs.

    It follows the output as long as the view is at the bottom: once the user
    has scrolled up to read something, new lines stop moving the view.
    """

    def __init__(self) -> None:
        super().__init__(
            hexpand=True,
            vexpand=True,
            margin_start=12,
            margin_end=12,
            margin_bottom=12,
        )
        self._buffer = Gtk.TextBuffer()
        self.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.set_child(
            Gtk.TextView(
                buffer=self._buffer,
                editable=False,
                cursor_visible=False,
                monospace=True,
                wrap_mode=Gtk.WrapMode.WORD_CHAR,
                left_margin=6,
                right_margin=6,
                top_margin=6,
                bottom_margin=6,
            )
        )
        # libadwaita style class, so the log is framed without any custom CSS.
        self.add_css_class("card")

    def clear(self) -> None:
        """Drop every line, before a new command starts."""
        self._buffer.set_text("")

    def append(self, line: str) -> None:
        """Add one line of output, scrolling down when the view was at the end."""
        follow = self._at_bottom()
        self._buffer.insert(self._buffer.get_end_iter(), line.rstrip("\n") + "\n", -1)
        if follow:
            # The new line is laid out after this turn of the loop, so the
            # scroll has to wait for it.
            GLib.idle_add(self._scroll_to_bottom)

    def _at_bottom(self) -> bool:
        adjustment = self.get_vadjustment()
        bottom = adjustment.get_upper() - adjustment.get_page_size()
        return adjustment.get_value() >= bottom - 1.0

    def _scroll_to_bottom(self) -> bool:
        adjustment = self.get_vadjustment()
        adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())
        return GLib.SOURCE_REMOVE
