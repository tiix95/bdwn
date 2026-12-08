#!/bin/sh
# bdwn-gui - wrapper launching the GTK front end of bdwn.
#
# /etc/bdwn/bdwn.conf is mode 0600 root:root (it holds the restic passphrase)
# and 'bdwn backup' / 'bdwn restore' need root, so the application runs as
# root. Started by a normal user, it re-executes itself through pkexec: the
# session's polkit agent shows the authentication dialog, and the polkit
# action shipped in /usr/share/polkit-1/actions describes it. pkexec hands
# DISPLAY and XAUTHORITY over to the privileged process, so the window shows
# up on the user's session (under Wayland, through XWayland).
#
# All the arguments are passed through to the Python module.
set -eu

if [ "$(id -u)" != "0" ]; then
    [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] || {
        echo "bdwn-gui: no graphical session (DISPLAY and WAYLAND_DISPLAY unset)" >&2
        exit 1
    }
    command -v pkexec >/dev/null 2>&1 || {
        echo "bdwn-gui: pkexec not found, start it as root instead" >&2
        exit 1
    }
    exec pkexec /usr/bin/bdwn-gui "$@"
fi

exec python3 -m bdwn_gui "$@"
