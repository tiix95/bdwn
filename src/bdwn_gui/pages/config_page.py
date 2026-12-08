"""Configuration page: /etc/bdwn/bdwn.conf, field by field.

The descriptions repeat what the comments of the shipped example config say, so
an admin reads the same explanation here and in the file. Adw.EntryRow has no
subtitle, so the explanation of a text field lives in its group description.
"""

from collections.abc import Callable, Iterable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk  # noqa: E402  (after require_version)

from bdwn_gui.config import DEFAULT_CONFIG_FILE, ConfigError, Settings  # noqa: E402
from bdwn_gui.config import load as load_settings  # noqa: E402
from bdwn_gui.config import save as save_settings  # noqa: E402
from bdwn_gui.pages import choose_folder, error_text, markup  # noqa: E402
from bdwn_gui.runner import set_timer, timer_enabled, timer_next_run  # noqa: E402
from bdwn_gui.task import run_async  # noqa: E402


def _browse_suffix(row: Adw.EntryRow, title: str) -> None:
    """Add a folder chooser button writing its result into the row."""
    button = Gtk.Button(
        icon_name="folder-open-symbolic",
        tooltip_text=title,
        valign=Gtk.Align.CENTER,
    )
    button.add_css_class("flat")
    button.connect("clicked", lambda _b: choose_folder(row, title, row.set_text))
    row.add_suffix(button)


class _ListGroup(Adw.PreferencesGroup):
    """An editable list of strings: one row per value, plus a row to add one.

    The add row takes a typed value, and with browse=True it also offers a
    folder chooser, which is how backup paths are picked.
    """

    def __init__(self, title: str, description: str, add_title: str, *, browse: bool) -> None:
        super().__init__(title=title, description=description)
        self._rows: dict[str, Adw.ActionRow] = {}
        self._entry = Adw.EntryRow(title=add_title, show_apply_button=True)
        self._entry.connect("apply", self._on_apply)
        if browse:
            button = Gtk.Button(
                icon_name="folder-open-symbolic",
                tooltip_text="Add a directory",
                valign=Gtk.Align.CENTER,
            )
            button.add_css_class("flat")
            button.connect(
                "clicked",
                lambda _b: choose_folder(self, "Add a directory", self._append),
            )
            self._entry.add_suffix(button)
        self.add(self._entry)

    def values(self) -> tuple[str, ...]:
        """The list as shown, in order."""
        return tuple(self._rows)

    def set_values(self, values: Iterable[str]) -> None:
        """Replace the whole list, dropping duplicates."""
        for row in self._rows.values():
            self.remove(row)
        self._rows.clear()
        for value in values:
            self._append(value)

    def _on_apply(self, entry: Adw.EntryRow) -> None:
        value = entry.get_text().strip()
        entry.set_text("")
        if value:
            self._append(value)

    def _append(self, value: str) -> None:
        if value in self._rows:
            return
        row = Adw.ActionRow(title=value, use_markup=False)
        button = Gtk.Button(
            icon_name="list-remove-symbolic",
            tooltip_text="Remove",
            valign=Gtk.Align.CENTER,
        )
        button.add_css_class("flat")
        button.connect("clicked", lambda _b, v=value: self._remove(v))
        row.add_suffix(button)
        self._rows[value] = row
        # The add row stays at the bottom of the list.
        self.remove(self._entry)
        self.add(row)
        self.add(self._entry)

    def _remove(self, value: str) -> None:
        row = self._rows.pop(value, None)
        if row is not None:
            self.remove(row)


class ConfigPage(Gtk.Box):
    """The settings of /etc/bdwn/bdwn.conf, read by reload() and written by save()."""

    def __init__(
        self,
        on_toast: Callable[[str], None],
        on_settings: Callable[[Settings], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._on_toast = on_toast
        self._on_settings = on_settings
        self._path = DEFAULT_CONFIG_FILE
        # Set while widgets are filled from the file, so the schedule switch
        # does not take a programmatic change for a click.
        self._syncing = False

        self._banner = Adw.Banner(revealed=False, button_label="Dismiss")
        self._banner.set_use_markup(False)
        self._banner.connect("button-clicked", lambda _b: self._banner.set_revealed(False))
        self.append(self._banner)

        page = Adw.PreferencesPage(vexpand=True)
        self.append(page)
        for group in self._build_groups():
            page.add(group)

    def _build_groups(self) -> list[Adw.PreferencesGroup]:
        repository = Adw.PreferencesGroup(
            title="Repository",
            description=(
                "Remote repository: sftp:HOST:/NAME, where HOST is a Host entry of "
                "/var/lib/bdwn/.ssh/config and NAME the directory created on the backup "
                "server. Local repository: an absolute path on this machine."
            ),
        )
        self._repo = Adw.EntryRow(title="Repository")
        self._password = Adw.PasswordEntryRow(title="Encryption passphrase")
        repository.add(self._repo)
        repository.add(self._password)

        self._paths = _ListGroup(
            "Backup paths",
            "Directories and files to back up. The backup runs as root, so any path works.",
            "Add path",
            browse=True,
        )
        self._excludes = _ListGroup(
            "Excludes",
            "Restic exclude patterns, for example *.tmp or /home/*/.cache.",
            "Add pattern",
            browse=False,
        )

        retention = Adw.PreferencesGroup(
            title="Retention",
            description=(
                "Applied after each backup. Leaving all three at 0 keeps every snapshot."
            ),
        )
        self._keep_daily = self._spin_row("Keep daily")
        self._keep_weekly = self._spin_row("Keep weekly")
        self._keep_monthly = self._spin_row("Keep monthly")
        for row in (self._keep_daily, self._keep_weekly, self._keep_monthly):
            retention.add(row)

        schedule = Adw.PreferencesGroup(
            title="Schedule",
            description="The bdwn.timer systemd unit, which runs the backup unattended.",
        )
        self._timer = Adw.SwitchRow(title="Run backups automatically")
        self._timer.connect("notify::active", self._on_timer_toggled)
        schedule.add(self._timer)

        self._zfs = _ListGroup(
            "ZFS datasets (optional)",
            (
                "Each entry is snapshotted recursively, every dataset below it is exported with "
                "'zfs send' into the backup, and the dumps are removed afterwards. Requires "
                "zfsutils-linux and the systemd drop-in."
            ),
            "Add dataset",
            browse=False,
        )

        advanced = Adw.PreferencesGroup(
            title="Advanced",
            description=(
                "Left empty, bdwn uses /var/cache/bdwn for the restic cache and "
                "/var/backups/bdwn/restore as the default restore target."
            ),
        )
        self._cache_dir = Adw.EntryRow(title="Cache directory")
        self._restore_dir = Adw.EntryRow(title="Restore directory")
        _browse_suffix(self._cache_dir, "Choose the cache directory")
        _browse_suffix(self._restore_dir, "Choose the restore directory")
        advanced.add(self._cache_dir)
        advanced.add(self._restore_dir)

        return [repository, self._paths, self._excludes, retention, schedule, self._zfs, advanced]

    @staticmethod
    def _spin_row(title: str) -> Adw.SpinRow:
        """A 0..9999 counter, 0 meaning "not set"."""
        row = Adw.SpinRow.new_with_range(0, 9999, 1)
        row.set_title(title)
        return row

    # --- the config file -----------------------------------------------------

    def settings(self) -> Settings:
        """The settings as currently shown by the page."""
        return Settings(
            repo=self._repo.get_text().strip(),
            password=self._password.get_text(),
            backup_paths=self._paths.values(),
            excludes=self._excludes.values(),
            zfs_datasets=self._zfs.values(),
            keep_daily=_keep(self._keep_daily),
            keep_weekly=_keep(self._keep_weekly),
            keep_monthly=_keep(self._keep_monthly),
            cache_dir=self._cache_dir.get_text().strip(),
            restore_dir=self._restore_dir.get_text().strip(),
        )

    def save(self) -> None:
        """Write the page back to the config file, or show why it cannot be."""
        settings = self.settings()
        try:
            save_settings(settings, self._path)
        except ConfigError as exc:
            self._show_error(str(exc))
            return
        except OSError as exc:
            self._show_error(f"cannot write {self._path}: {exc}")
            return
        self._banner.set_revealed(False)
        self._on_toast(f"Configuration saved to {self._path}")
        self._on_settings(settings)

    def reload(self) -> None:
        """Re-read the config file and the timer state, discarding any edit."""
        try:
            settings = load_settings(self._path)
        except ConfigError as exc:
            self._show_error(str(exc))
            settings = Settings()
        else:
            self._banner.set_revealed(False)
        self._apply(settings)
        self._on_settings(settings)
        self._refresh_timer()

    def _apply(self, settings: Settings) -> None:
        self._syncing = True
        self._repo.set_text(settings.repo)
        self._password.set_text(settings.password)
        self._paths.set_values(settings.backup_paths)
        self._excludes.set_values(settings.excludes)
        self._zfs.set_values(settings.zfs_datasets)
        self._keep_daily.set_value(_to_number(settings.keep_daily))
        self._keep_weekly.set_value(_to_number(settings.keep_weekly))
        self._keep_monthly.set_value(_to_number(settings.keep_monthly))
        self._cache_dir.set_text(settings.cache_dir)
        self._restore_dir.set_text(settings.restore_dir)
        self._syncing = False

    def _show_error(self, message: str) -> None:
        self._banner.set_title(message)
        self._banner.set_revealed(True)

    # --- the systemd timer ---------------------------------------------------

    def _refresh_timer(self) -> None:
        """Read the timer state; systemctl is a command, so it runs off the loop."""

        def done(state: tuple[bool, str]) -> None:
            enabled, next_run = state
            self._syncing = True
            self._timer.set_active(enabled)
            self._syncing = False
            self._timer.set_subtitle(markup(next_run) if next_run else "")

        def failed(exc: Exception) -> None:
            self._timer.set_subtitle("")
            self._on_toast(f"Cannot read the timer state: {error_text(exc)}")

        run_async(lambda: (timer_enabled(), timer_next_run()), done, failed)

    def _on_timer_toggled(self, row: Adw.SwitchRow, _param: object) -> None:
        if self._syncing:
            return
        wanted = row.get_active()
        row.set_sensitive(False)

        def done(_result: None) -> None:
            row.set_sensitive(True)
            self._on_toast("Backup timer enabled" if wanted else "Backup timer disabled")
            self._refresh_timer()

        def failed(exc: Exception) -> None:
            row.set_sensitive(True)
            self._syncing = True
            row.set_active(not wanted)
            self._syncing = False
            self._show_error(error_text(exc))

        run_async(lambda: set_timer(wanted), done, failed)


def _keep(row: Adw.SpinRow) -> str:
    """A retention counter as the config file stores it: 0 means "not set"."""
    value = int(row.get_value())
    return "" if value <= 0 else str(value)


def _to_number(value: str) -> float:
    """A retention counter as the spin row shows it; anything unreadable is 0."""
    try:
        return float(int(value))
    except ValueError:
        return 0.0
