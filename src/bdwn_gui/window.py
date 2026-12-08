"""Main window: a view stack over the four pages of the bdwn desktop client.

The pages are independent. The only coupling is the Snapshots page handing a
snapshot to the Restore page, and the Configuration page handing the settings
it just read or wrote to whoever needs them; both go through callbacks given
here, so no page reaches for another one.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, GObject, Gtk  # noqa: E402  (after require_version)

from bdwn_gui.config import Settings  # noqa: E402
from bdwn_gui.pages.backup_page import BackupPage  # noqa: E402
from bdwn_gui.pages.config_page import ConfigPage  # noqa: E402
from bdwn_gui.pages.restore_page import RestorePage  # noqa: E402
from bdwn_gui.pages.snapshots_page import SnapshotsPage  # noqa: E402
from bdwn_gui.runner import Snapshot  # noqa: E402


class BdwnWindow(Adw.ApplicationWindow):
    """Configuration, Backup, Snapshots and Restore, in that order."""

    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)
        self.set_title("BackDown")
        self.set_default_size(980, 720)

        self._stack = Adw.ViewStack()
        self._config_page = ConfigPage(on_toast=self.toast, on_settings=self._on_settings)
        self._backup_page = BackupPage(on_toast=self.toast)
        self._restore_page = RestorePage(
            on_toast=self.toast,
            on_load_request=self._load_snapshots,
        )
        self._snapshots_page = SnapshotsPage(
            on_toast=self.toast,
            on_loaded=self._restore_page.set_snapshots,
            on_activated=self._open_restore,
        )
        self._stack.add_titled_with_icon(
            self._config_page, "config", "Configuration", "document-edit-symbolic"
        )
        self._stack.add_titled_with_icon(
            self._backup_page, "backup", "Backup", "media-playback-start-symbolic"
        )
        self._stack.add_titled_with_icon(
            self._snapshots_page, "snapshots", "Snapshots", "view-list-symbolic"
        )
        self._stack.add_titled_with_icon(
            self._restore_page, "restore", "Restore", "document-revert-symbolic"
        )
        self._stack.connect("notify::visible-child-name", self._on_page_changed)

        for name, handler in (("save", self._on_save), ("reload", self._on_reload)):
            action = Gio.SimpleAction.new(name)
            action.connect("activate", handler)
            self.add_action(action)

        switcher = Adw.ViewSwitcher(stack=self._stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        header = Adw.HeaderBar(title_widget=switcher)
        self._save_button = Gtk.Button(
            label="Save",
            action_name="win.save",
            tooltip_text="Write the configuration file",
        )
        self._save_button.add_css_class("suggested-action")
        header.pack_start(self._save_button)

        menu = Gio.Menu()
        menu.append("Reload configuration", "win.reload")
        menu.append("Quit", "app.quit")
        header.pack_end(
            Gtk.MenuButton(
                icon_name="open-menu-symbolic",
                menu_model=menu,
                tooltip_text="Main menu",
            )
        )

        switcher_bar = Adw.ViewSwitcherBar(stack=self._stack)
        content = Adw.ToolbarView(content=self._stack)
        content.add_top_bar(header)
        content.add_bottom_bar(switcher_bar)
        self._toasts = Adw.ToastOverlay(child=content)
        self.set_content(self._toasts)

        # Narrow window: the switcher moves from the header to the bottom bar,
        # where the header then shows the window title instead.
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 600px"))
        # The setter needs a typed empty value: a plain None is not a GValue.
        narrow.add_setter(header, "title-widget", GObject.Value(Gtk.Widget))
        narrow.add_setter(switcher_bar, "reveal", True)
        self.add_breakpoint(narrow)

        self._config_page.reload()

    def toast(self, message: str) -> None:
        """Show a transient message; every page reports through this."""
        # use_markup off: a message carrying command output is plain text.
        self._toasts.add_toast(Adw.Toast(title=message, timeout=4, use_markup=False))

    def _on_page_changed(self, _stack: Adw.ViewStack, _param: object) -> None:
        # Save only means anything on the Configuration page.
        self._save_button.set_visible(self._stack.get_visible_child_name() == "config")

    def _on_save(self, _action: Gio.SimpleAction, _param: object) -> None:
        self._config_page.save()

    def _on_reload(self, _action: Gio.SimpleAction, _param: object) -> None:
        self._config_page.reload()
        self._stack.set_visible_child_name("config")
        self.toast("Configuration reloaded")

    def _on_settings(self, settings: Settings) -> None:
        self._restore_page.apply_settings(settings)

    def _load_snapshots(self) -> None:
        """The Restore page asking for the list the Snapshots page owns."""
        self._snapshots_page.refresh()

    def _open_restore(self, snapshot: Snapshot) -> None:
        self._restore_page.select_snapshot(snapshot)
        self._stack.set_visible_child_name("restore")
