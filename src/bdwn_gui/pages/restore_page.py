"""Restore page: pick a snapshot, browse it, bring files back.

The roots of a snapshot are its own paths; descending into a directory is one
'bdwn list' call, which talks to the repository and therefore runs off the main
loop. The restore itself streams into the same kind of log as the Backup page.
"""

from collections.abc import Callable, Sequence

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk, Pango  # noqa: E402  (after require_version)

from bdwn_gui.config import Settings  # noqa: E402
from bdwn_gui.pages import LogView, choose_folder, error_text  # noqa: E402
from bdwn_gui.pages import human_size, local_time, markup, toolbar  # noqa: E402
from bdwn_gui.runner import Command, Entry, Snapshot, entries, restore  # noqa: E402
from bdwn_gui.task import run_async, stream  # noqa: E402

DEFAULT_RESTORE_DIR = "/var/backups/bdwn/restore"


class RestorePage(Gtk.Box):
    """A snapshot browser above the log of the restore it starts."""

    def __init__(
        self,
        on_toast: Callable[[str], None],
        on_load_request: Callable[[], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._on_toast = on_toast
        self._on_load_request = on_load_request
        self._snapshots: list[Snapshot] = []
        self._current: Snapshot | None = None
        # Locations visited in the current snapshot; None is the root listing,
        # the last one is what the browser shows.
        self._history: list[str | None] = [None]
        self._entries: list[Entry] = []
        self._checks: list[Gtk.CheckButton] = []
        self._selected: set[str] = set()
        self._default_target = DEFAULT_RESTORE_DIR
        self._command: Command | None = None
        # Set while rows are built, so filling a check button is not a click.
        self._building = False

        self.append(self._build_settings())
        self.append(self._build_browser_toolbar())
        self.append(self._build_browser())

    # --- widgets -------------------------------------------------------------

    def _build_settings(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(margin_top=12, margin_start=12, margin_end=12)

        self._combo = Adw.ComboRow(
            title="Snapshot",
            subtitle="Nothing loaded yet",
            model=Gtk.StringList(),
        )
        self._combo.connect("notify::selected", self._on_snapshot_selected)
        load_button = Gtk.Button(
            icon_name="view-refresh-symbolic",
            tooltip_text="Load the snapshot list",
            valign=Gtk.Align.CENTER,
        )
        load_button.add_css_class("flat")
        load_button.connect("clicked", lambda _b: self._on_load_request())
        self._combo.add_suffix(load_button)
        group.add(self._combo)

        self._target = Adw.EntryRow(title="Target directory", text=DEFAULT_RESTORE_DIR)
        browse_button = Gtk.Button(
            icon_name="folder-open-symbolic",
            tooltip_text="Choose the target directory",
            valign=Gtk.Align.CENTER,
        )
        browse_button.add_css_class("flat")
        browse_button.connect(
            "clicked",
            lambda _b: choose_folder(self, "Choose the target directory", self._target.set_text),
        )
        self._target.add_suffix(browse_button)
        group.add(self._target)

        self._selection = Adw.ActionRow(title="Selection", use_markup=False)
        clear_button = Gtk.Button(label="Clear", valign=Gtk.Align.CENTER)
        clear_button.add_css_class("flat")
        clear_button.connect("clicked", lambda _b: self._clear_selection())
        self._selection.add_suffix(clear_button)
        group.add(self._selection)
        self._update_selection()
        return group

    def _build_browser_toolbar(self) -> Gtk.Box:
        self._up_button = Gtk.Button(
            icon_name="go-up-symbolic",
            tooltip_text="Up one directory",
            sensitive=False,
        )
        self._up_button.connect("clicked", lambda _b: self._go_up())
        self._location = Gtk.Label(
            label="",
            xalign=0.0,
            hexpand=True,
            ellipsize=Pango.EllipsizeMode.START,
        )
        self._location.add_css_class("dim-label")
        self._spinner = Adw.Spinner(visible=False, valign=Gtk.Align.CENTER)

        self._restore_button = Gtk.Button(
            child=Adw.ButtonContent(icon_name="document-revert-symbolic", label="Restore"),
            tooltip_text="Run bdwn restore",
        )
        self._restore_button.add_css_class("suggested-action")
        self._restore_button.connect("clicked", lambda _b: self._confirm_restore())
        self._stop_button = Gtk.Button(label="Stop", sensitive=False)
        self._stop_button.add_css_class("destructive-action")
        self._stop_button.connect("clicked", lambda _b: self._stop())

        return toolbar(
            self._up_button,
            self._location,
            self._spinner,
            self._restore_button,
            self._stop_button,
        )

    def _build_browser(self) -> Gtk.Paned:
        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._list.add_css_class("boxed-list")
        self._list.connect("row-activated", self._on_row_activated)
        placeholder = Gtk.Label(label="No snapshot selected", margin_top=24, margin_bottom=24)
        placeholder.add_css_class("dim-label")
        self._list.set_placeholder(placeholder)

        browser = Gtk.ScrolledWindow(
            child=Adw.Clamp(child=self._list, maximum_size=900, margin_bottom=12),
            hscrollbar_policy=Gtk.PolicyType.NEVER,
        )
        self._log = LogView()

        paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL, vexpand=True, position=380)
        paned.set_shrink_start_child(False)
        paned.set_shrink_end_child(False)
        paned.set_start_child(browser)
        paned.set_end_child(self._log)
        return paned

    # --- what the window feeds in -------------------------------------------

    def apply_settings(self, settings: Settings) -> None:
        """Pre-fill the target directory from the configuration."""
        target = settings.restore_dir or DEFAULT_RESTORE_DIR
        if self._target.get_text().strip() in ("", self._default_target):
            self._target.set_text(target)
        self._default_target = target

    def set_snapshots(self, items: Sequence[Snapshot]) -> None:
        """Fill the snapshot chooser with the list the Snapshots page loaded."""
        self._snapshots = list(items)
        model = Gtk.StringList()
        for snapshot in self._snapshots:
            model.append(f"{local_time(snapshot.time)} - {snapshot.short_id}")
        self._building = True
        self._combo.set_model(model)
        self._building = False
        if not self._snapshots:
            self._combo.set_subtitle("Nothing loaded yet")
            self._current = None
            self._list.remove_all()
            return
        self._combo.set_selected(0)
        self._select(self._snapshots[0])

    def select_snapshot(self, snapshot: Snapshot) -> None:
        """Show that snapshot, as the Snapshots page asks on row activation."""
        for index, candidate in enumerate(self._snapshots):
            if candidate.short_id == snapshot.short_id:
                self._building = True
                self._combo.set_selected(index)
                self._building = False
                break
        self._select(snapshot)

    # --- browsing ------------------------------------------------------------

    def _on_snapshot_selected(self, combo: Adw.ComboRow, _param: object) -> None:
        if self._building:
            return
        index = combo.get_selected()
        if 0 <= index < len(self._snapshots):
            self._select(self._snapshots[index])

    def _select(self, snapshot: Snapshot) -> None:
        self._current = snapshot
        self._combo.set_subtitle(
            markup(
                f"{snapshot.hostname}, {human_size(snapshot.size)}, "
                f"taken {local_time(snapshot.time)}"
            )
        )
        self._history = [None]
        self._clear_selection()
        self._show_location()

    def _go_up(self) -> None:
        if len(self._history) > 1:
            self._history.pop()
            self._show_location()

    def _show_location(self) -> None:
        """List the current location: the snapshot roots, or one directory."""
        snapshot = self._current
        if snapshot is None:
            return
        path = self._history[-1]
        self._up_button.set_sensitive(len(self._history) > 1)
        if path is None:
            self._location.set_label(f"Snapshot {snapshot.short_id}: top level")
            roots = [
                Entry(path=root, name=root, is_dir=True, size=0, mtime=None)
                for root in snapshot.paths
            ]
            self._fill(roots)
            return
        self._location.set_label(path)
        self._set_busy(True)
        snapshot_id = snapshot.short_id

        def done(found: list[Entry]) -> None:
            self._set_busy(False)
            self._fill(found)

        def failed(exc: Exception) -> None:
            self._set_busy(False)
            self._fill([])
            self._on_toast(f"Cannot list {path}: {error_text(exc)}")

        run_async(lambda: entries(snapshot_id, path), done, failed)

    def _fill(self, found: Sequence[Entry]) -> None:
        self._entries = list(found)
        self._checks = []
        self._list.remove_all()
        self._building = True
        for entry in self._entries:
            row, check = _entry_row(entry, entry.path in self._selected)
            check.connect("toggled", self._on_check_toggled, entry.path)
            self._checks.append(check)
            self._list.append(row)
        self._building = False

    def _on_row_activated(self, _list: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        index = row.get_index()
        if not 0 <= index < len(self._entries):
            return
        entry = self._entries[index]
        if entry.is_dir:
            self._history.append(entry.path)
            self._show_location()
            return
        check = self._checks[index]
        check.set_active(not check.get_active())

    def _set_busy(self, busy: bool) -> None:
        self._spinner.set_visible(busy)
        self._list.set_sensitive(not busy)
        self._up_button.set_sensitive(not busy and len(self._history) > 1)

    # --- selection -----------------------------------------------------------

    def _on_check_toggled(self, check: Gtk.CheckButton, path: str) -> None:
        if self._building:
            return
        if check.get_active():
            self._selected.add(path)
        else:
            self._selected.discard(path)
        self._update_selection()

    def _clear_selection(self) -> None:
        self._selected.clear()
        self._building = True
        for check in self._checks:
            check.set_active(False)
        self._building = False
        self._update_selection()

    def _update_selection(self) -> None:
        if not self._selected:
            self._selection.set_subtitle(
                "Nothing selected: the whole snapshot is restored"
            )
            self._selection.set_tooltip_text(None)
            return
        self._selection.set_subtitle(f"{len(self._selected)} item(s) selected")
        self._selection.set_tooltip_text("\n".join(sorted(self._selected)))

    # --- restoring -----------------------------------------------------------

    def _confirm_restore(self) -> None:
        snapshot = self._current
        if snapshot is None:
            self._on_toast("Choose a snapshot first")
            return
        target = self._target.get_text().strip() or self._default_target
        includes = sorted(self._selected)
        what = f"{len(includes)} selected item(s)" if includes else "the whole snapshot"
        dialog = Adw.AlertDialog(
            heading="Restore files?",
            body=(
                f"Restoring {what} from snapshot {snapshot.short_id} into {target}.\n\n"
                "Files already there are overwritten."
            ),
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("restore", "Restore")
        dialog.set_response_appearance("restore", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_confirmed, target, includes)
        dialog.present(self)

    def _on_confirmed(
        self,
        _dialog: Adw.AlertDialog,
        response: str,
        target: str,
        includes: list[str],
    ) -> None:
        if response != "restore":
            return
        self._start_restore(target, includes)

    def _start_restore(self, target: str, includes: list[str]) -> None:
        snapshot = self._current
        if snapshot is None or self._command is not None:
            return
        self._log.clear()
        self._log.append(f"Running: bdwn restore {snapshot.short_id} --target {target}")
        try:
            command = restore(snapshot.short_id, target, includes)
        except Exception as exc:  # pylint: disable=broad-except
            # A missing /usr/bin/bdwn lands here: report it, do not crash.
            self._log.append(error_text(exc))
            self._on_toast(f"Restore could not be started: {error_text(exc)}")
            return
        self._command = command
        self._set_restoring(True)
        stream(command, self._log.append, self._on_restore_done)

    def _stop(self) -> None:
        if self._command is not None:
            self._log.append("Stopping...")
            self._command.stop()

    def _on_restore_done(self, code: int) -> None:
        self._command = None
        self._set_restoring(False)
        if code == 0:
            self._log.append("Restore finished successfully")
            self._on_toast("Restore finished successfully")
            return
        self._log.append(f"Restore failed with exit code {code}")
        self._on_toast(f"Restore failed with exit code {code}")

    def _set_restoring(self, running: bool) -> None:
        self._restore_button.set_sensitive(not running)
        self._stop_button.set_sensitive(running)
        self._spinner.set_visible(running)


def _entry_row(entry: Entry, selected: bool) -> tuple[Adw.ActionRow, Gtk.CheckButton]:
    """One entry of a snapshot: its check button, its size and its mtime."""
    if entry.is_dir:
        # The roots of a snapshot carry neither size nor mtime: no subtitle at
        # all there, rather than a row hanging under a lone dash.
        details = local_time(entry.mtime) if entry.mtime else ""
    else:
        details = f"{human_size(entry.size)} - {local_time(entry.mtime)}"
    row = Adw.ActionRow(
        title=entry.name,
        subtitle=markup(details),
        use_markup=False,
        activatable=True,
        tooltip_text=entry.path,
    )
    check = Gtk.CheckButton(active=selected, valign=Gtk.Align.CENTER)
    check.set_tooltip_text("Restore this entry")
    row.add_prefix(check)
    row.add_prefix(
        Gtk.Image(icon_name="folder-symbolic" if entry.is_dir else "text-x-generic-symbolic")
    )
    if entry.is_dir:
        row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
    return row, check
