"""Reading and writing /etc/bdwn/bdwn.conf.

The file is plain shell syntax (KEY="value", one per line) sourced by
/usr/bin/bdwn. It is not sourced here, it is parsed: only KEY=VALUE lines are
read and unknown keys are ignored, because the shipped file holds many keys
this application does not manage (zfs-sync, export, libvirt).

Writing rewrites the file in place: the 130 lines of documentation comments it
ships with, the blank lines and the unmanaged keys all keep their place. Only
the value of a managed key changes, and a key cleared in the GUI loses its
assignment line while its documentation comment stays.
"""

from dataclasses import dataclass
from os import chmod, chown, fdopen, stat_result
from pathlib import Path
from re import compile as re_compile
from tempfile import mkstemp

DEFAULT_CONFIG_FILE = Path("/etc/bdwn/bdwn.conf")
EXAMPLE_CONFIG_FILE = Path("/usr/share/bdwn/bdwn.conf.example")

# KEY=value, as written in the shipped example. Anything else (comments,
# blank lines, shell constructs) is ignored.
_ASSIGNMENT = re_compile(r"^\s*(?P<key>[A-Za-z_][A-Za-z0-9_]*)=(?P<value>.*)$")
# '# KEY=value', the commented documentation line of an optional key: a new
# assignment is inserted right below it so the comment keeps describing it.
_COMMENTED = re_compile(r"^\s*#\s*(?P<key>[A-Za-z_][A-Za-z0-9_]*)=")

# The keys this application manages: config key, Settings field, and the label
# used in error messages. The order is also the order in which missing keys are
# appended to a file holding none of them.
_MANAGED: tuple[tuple[str, str, str], ...] = (
    ("BDWN_REPO", "repo", "repository"),
    ("RESTIC_PASSWORD", "password", "passphrase"),
    ("BACKUP_PATHS", "backup_paths", "backup paths"),
    ("BDWN_EXCLUDES", "excludes", "exclude patterns"),
    ("BDWN_ZFS_DATASETS", "zfs_datasets", "ZFS datasets"),
    ("BDWN_KEEP_DAILY", "keep_daily", "daily snapshots to keep"),
    ("BDWN_KEEP_WEEKLY", "keep_weekly", "weekly snapshots to keep"),
    ("BDWN_KEEP_MONTHLY", "keep_monthly", "monthly snapshots to keep"),
    ("BDWN_CACHE_DIR", "cache_dir", "cache directory"),
    ("BDWN_RESTORE_DIR", "restore_dir", "restore directory"),
)
_FIELDS = {key: field for key, field, _ in _MANAGED}
_LABELS = {field: label for _, field, label in _MANAGED}
# How one entry of a list value is called in an error message.
_ITEM = {"backup_paths": "a path", "excludes": "a pattern", "zfs_datasets": "a dataset"}
# The file is sourced by /bin/sh, so these would break it or inject code.
_FORBIDDEN = '"\\$`'


class ConfigError(Exception):
    """Raised on an unusable value, or on a file that cannot be read/written."""


@dataclass(frozen=True)
class Settings:
    """The keys of bdwn.conf the GUI edits. An empty value means key absent."""

    repo: str = ""
    password: str = ""
    backup_paths: tuple[str, ...] = ()
    excludes: tuple[str, ...] = ()
    zfs_datasets: tuple[str, ...] = ()
    keep_daily: str = ""
    keep_weekly: str = ""
    keep_monthly: str = ""
    cache_dir: str = ""
    restore_dir: str = ""


def _unquote(raw: str) -> str:
    """Return the value of a shell assignment: quoted string or bare word."""
    value = raw.strip()
    if value[:1] in ('"', "'"):
        quote = value[0]
        end = value.find(quote, 1)
        return value[1:end] if end > 0 else value[1:]
    # Bare word: stops at the first space or trailing comment, as the shell does.
    words = value.split("#", 1)[0].split()
    return words[0] if words else ""


def parse(text: str) -> Settings:
    """Build Settings from the contents of a config file.

    A key written more than once keeps its last active value, as the shell
    does when it sources the file.
    """
    values: dict[str, str] = {}
    for line in text.splitlines():
        match = _ASSIGNMENT.match(line)
        if not match:
            continue
        field = _FIELDS.get(match.group("key"))
        if field is not None:
            values[field] = _unquote(match.group("value"))
    return Settings(
        repo=values.get("repo", ""),
        password=values.get("password", ""),
        backup_paths=tuple(values.get("backup_paths", "").split()),
        excludes=tuple(values.get("excludes", "").split()),
        zfs_datasets=tuple(values.get("zfs_datasets", "").split()),
        keep_daily=values.get("keep_daily", ""),
        keep_weekly=values.get("keep_weekly", ""),
        keep_monthly=values.get("keep_monthly", ""),
        cache_dir=values.get("cache_dir", ""),
        restore_dir=values.get("restore_dir", ""),
    )


def load(path: Path = DEFAULT_CONFIG_FILE) -> Settings:
    """Read the config file. A missing file is not an error: defaults apply."""
    try:
        return parse(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Settings()
    except PermissionError as exc:
        raise ConfigError(
            f"cannot read {path}: it holds the backup passphrase and is readable by "
            f"root only, so bdwn-gui must run as root ({exc.strerror})"
        ) from exc
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc


def _check_characters(label: str, value: str) -> None:
    for char in _FORBIDDEN:
        if char in value:
            raise ConfigError(
                f"{label}: the character {char} is not allowed, the file is sourced "
                f"by /bin/sh: {value}"
            )


def _check_count(label: str, value: str) -> None:
    if value and not (value.isdigit() and int(value) > 0):
        raise ConfigError(f"{label}: not a positive number: {value}")


def _check_absolute(label: str, value: str) -> None:
    if value and not value.startswith("/"):
        raise ConfigError(f"{label}: not an absolute path: {value}")


def validate(settings: Settings) -> None:
    """Raise ConfigError when the settings would give an unusable bdwn.conf."""
    if not settings.repo:
        raise ConfigError("repository: required (sftp:<ssh-host>:/<name> or a local path)")
    if not settings.password:
        raise ConfigError("passphrase: required, it encrypts the repository")
    if not settings.backup_paths:
        raise ConfigError("backup paths: at least one directory or file is required")

    for _, field, label in _MANAGED:
        value = getattr(settings, field)
        if isinstance(value, tuple):
            for entry in value:
                _check_characters(label, entry)
                # bdwn splits these lists on whitespace, so an entry holding a
                # space would reach restic as two arguments.
                if entry.split() != [entry]:
                    raise ConfigError(f"{label}: {_ITEM[field]} cannot contain spaces: {entry}")
        else:
            _check_characters(label, value)

    _check_count(_LABELS["keep_daily"], settings.keep_daily)
    _check_count(_LABELS["keep_weekly"], settings.keep_weekly)
    _check_count(_LABELS["keep_monthly"], settings.keep_monthly)
    _check_absolute(_LABELS["cache_dir"], settings.cache_dir)
    _check_absolute(_LABELS["restore_dir"], settings.restore_dir)


def _read_lines(path: Path) -> list[str]:
    """Lines of the file to rewrite: the existing one, else the shipped
    example so its documentation is kept, else nothing at all.
    """
    try:
        return path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        pass
    except PermissionError as exc:
        raise ConfigError(
            f"cannot read {path}: bdwn-gui must run as root ({exc.strerror})"
        ) from exc
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    try:
        return EXAMPLE_CONFIG_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []


def _apply(lines: list[str], key: str, value: str) -> list[str]:
    """Return the lines with KEY set to value, or with KEY dropped when the
    value is empty. The position of an existing assignment is kept.
    """
    active = [
        index for index, line in enumerate(lines)
        if (match := _ASSIGNMENT.match(line)) and match.group("key") == key
    ]
    if not value:
        return [line for index, line in enumerate(lines) if index not in set(active)]

    assignment = f'{key}="{value}"'
    if active:
        # The last one is the one the shell would keep.
        kept = lines.copy()
        kept[active[-1]] = assignment
        return kept

    documented = [
        index for index, line in enumerate(lines)
        if (match := _COMMENTED.match(line)) and match.group("key") == key
    ]
    if documented:
        # Right below its documentation comment, which stays above the value.
        return lines[:documented[-1] + 1] + [assignment] + lines[documented[-1] + 1:]
    return lines + [assignment]


def _write(path: Path, lines: list[str]) -> None:
    """Replace the file by these lines, atomically, without widening its mode."""
    info: stat_result | None
    try:
        info = path.stat()
    except OSError:
        info = None
    try:
        handle, name = mkstemp(dir=path.parent, prefix=f".{path.name}.")
    except OSError as exc:
        # Missing or read-only directory: the UI expects a ConfigError to show.
        raise ConfigError(f"cannot write {path}: {exc}") from exc
    temp = Path(name)
    try:
        with fdopen(handle, "w", encoding="utf-8") as stream:
            stream.writelines(f"{line}\n" for line in lines)
        if info is None:
            # New file: it holds the passphrase, so root only, like bdwn.conf.
            chmod(temp, 0o600)
        else:
            chmod(temp, info.st_mode & 0o7777)
            chown(temp, info.st_uid, info.st_gid)
        temp.replace(path)
    except OSError as exc:
        temp.unlink(missing_ok=True)
        raise ConfigError(f"cannot write {path}: {exc}") from exc


def save(settings: Settings, path: Path = DEFAULT_CONFIG_FILE) -> None:
    """Validate the settings and write them into the config file in place."""
    validate(settings)
    lines = _read_lines(path)
    for key, field, _ in _MANAGED:
        value = getattr(settings, field)
        lines = _apply(lines, key, " ".join(value) if isinstance(value, tuple) else value)
    _write(path, lines)
