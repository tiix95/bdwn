"""Snapshots page: what the repository holds, newest first.

Reading the list talks to the repository, so it is never done at startup: the
admin asks for it with Refresh, and activating a row hands the snapshot over to
the Restore page.
"""

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk, Pango  # noqa: E402  (after require_version)

from bdwn_gui.pages import error_text, human_size, local_time, markup, toolbar  # noqa: E402
from bdwn_gui.runner import Snapshot, snapshots  # noqa: E402
from bdwn_gui.task import run_async  # noqa: E402


class SnapshotsPage(Gtk.Box):
    """The snapshot list, with its loading, empty and error states."""

    def __init__(
        self,
        on_toast: Callable[[str], None],
        on_loaded: Callable[[list[Snapshot]], None],
        on_activated: Callable[[Snapshot], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._on_toast = on_toast
        self._on_loaded = on_loaded
        self._on_activated = on_activated
        self._snapshots: list[Snapshot] = []
        self._loading = False

        self._refresh_button = Gtk.Button(
            child=Adw.ButtonContent(icon_name="view-refresh-symbolic", label="Refresh"),
            tooltip_text="Read the snapshot list from the repository",
        )
        self._refresh_button.connect("clicked", lambda _b: self.refresh())
        self._spinner = Adw.Spinner(visible=False, valign=Gtk.Align.CENTER)
        self._count = Gtk.Label(label="", xalign=0.0, hexpand=True)
        self._count.add_css_class("dim-label")

        self.append(toolbar(self._refresh_button, self._spinner, self._count))

        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._list.add_css_class("boxed-list")
        self._list.connect("row-activated", self._on_row_activated)

        self._status = Adw.StatusPage(
            icon_name="view-list-symbolic",
            title="No snapshots loaded",
            description="Press Refresh to read the repository. It can take a while over SFTP.",
        )
        load_button = Gtk.Button(label="Refresh", halign=Gtk.Align.CENTER)
        load_button.add_css_class("pill")
        load_button.add_css_class("suggested-action")
        load_button.connect("clicked", lambda _b: self.refresh())
        self._status.set_child(load_button)

        self._stack = Gtk.Stack(vexpand=True)
        self._stack.add_named(self._status, "status")
        self._stack.add_named(
            Gtk.ScrolledWindow(
                child=Adw.Clamp(child=self._list, maximum_size=900, margin_bottom=12),
                hscrollbar_policy=Gtk.PolicyType.NEVER,
            ),
            "list",
        )
        self._stack.add_named(
            Adw.Spinner(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, width_request=32),
            "loading",
        )
        self.append(self._stack)

    def refresh(self) -> None:
        """Reload the snapshot list off the main loop; it talks to the repository."""
        if self._loading:
            return
        self._loading = True
        self._refresh_button.set_sensitive(False)
        self._spinner.set_visible(True)
        self._count.set_label("Reading the repository...")
        if not self._snapshots:
            self._stack.set_visible_child_name("loading")
        run_async(snapshots, self._on_snapshots, self._on_failure)

    def _on_snapshots(self, items: list[Snapshot]) -> None:
        self._done_loading()
        self._snapshots = items
        self._list.remove_all()
        for snapshot in items:
            self._list.append(_snapshot_row(snapshot))
        if items:
            self._count.set_label(f"{len(items)} snapshot(s), newest first")
            self._stack.set_visible_child_name("list")
        else:
            self._count.set_label("")
            self._status.set_title("No snapshots yet")
            self._status.set_description(
                "The repository is reachable but holds nothing. Run a backup first."
            )
            self._stack.set_visible_child_name("status")
        self._on_loaded(items)

    def _on_failure(self, exc: Exception) -> None:
        self._done_loading()
        self._count.set_label("")
        self._status.set_title("Cannot read the repository")
        # The output of the failed bdwn call is what names the real cause.
        self._status.set_description(markup(error_text(exc)))
        self._stack.set_visible_child_name("status")
        self._on_toast("Cannot read the repository")

    def _done_loading(self) -> None:
        self._loading = False
        self._refresh_button.set_sensitive(True)
        self._spinner.set_visible(False)

    def _on_row_activated(self, _list: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        index = row.get_index()
        if 0 <= index < len(self._snapshots):
            self._on_activated(self._snapshots[index])


def _snapshot_row(snapshot: Snapshot) -> Adw.ActionRow:
    """One snapshot: time, short id, host and size, with its paths on the right."""
    row = Adw.ActionRow(
        title=local_time(snapshot.time),
        subtitle=markup(
            f"{snapshot.short_id} - {snapshot.hostname} - {human_size(snapshot.size)}"
        ),
        use_markup=False,
        activatable=True,
        tooltip_text="Browse and restore this snapshot",
    )
    paths = Gtk.Label(
        label=" ".join(snapshot.paths),
        ellipsize=Pango.EllipsizeMode.START,
        max_width_chars=36,
        xalign=1.0,
    )
    paths.add_css_class("dim-label")
    row.add_suffix(paths)
    row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
    return row
