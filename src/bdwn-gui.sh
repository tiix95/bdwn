#!/bin/sh
# bdwn-gui - wrapper launching the GTK front end of bdwn.
#
# /etc/bdwn/bdwn.conf is mode 0600 root:root (it holds the restic passphrase)
# and 'bdwn backup' / 'bdwn restore' need root, so the application runs as
# root. Started by a normal user, it re-executes itself through pkexec: the
# session's polkit agent shows the authentication dialog, and the polkit
# action shipped in /usr/share/polkit-1/actions describes it.
#
# Getting the window onto the user's session across that boundary is the only
# delicate part. pkexec resets the environment to a minimal one and keeps only
# DISPLAY and XAUTHORITY (the action is annotated allow_gui): WAYLAND_DISPLAY
# and XDG_RUNTIME_DIR are dropped, so on a Wayland session the privileged
# process would fall back to XWayland and need an X cookie it usually cannot
# find. DBUS_SESSION_BUS_ADDRESS goes the same way, and without it there is no
# notification daemon to announce a backup to. Since the wrapper re-executes
# itself, both are handed to the privileged branch as arguments and re-exported
# there; pkexec still runs /usr/bin/bdwn-gui, which is what the polkit action
# matches on.
#
# All the remaining arguments are passed through to the Python module.
set -eu

die() { echo "bdwn-gui: $*" >&2; exit 1; }

# Runtime directory for the privileged process. Pointing it at the user's own
# /run/user/<uid> would leave root-owned files behind (dconf, shm) and break
# the session's later writes, so root gets one of its own.
ROOT_RUNTIME_DIR="/run/bdwn-gui"

if [ "$(id -u)" != "0" ]; then
    [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] ||
        die "no graphical session (DISPLAY and WAYLAND_DISPLAY unset)"
    command -v pkexec > /dev/null 2>&1 ||
        die "pkexec not found, start it as root instead"

    RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"

    # Desktop notifications: DBUS_SESSION_BUS_ADDRESS is dropped as well, and
    # without it the application has no notification daemon to talk to. Root is
    # allowed on the user's session bus (dbus treats uid 0 as a superset of any
    # user), so the address goes across the same way. Sessions that do not
    # export it still have the bus at its standard place.
    bus="${DBUS_SESSION_BUS_ADDRESS:-}"
    if [ -z "$bus" ] && [ -S "${RUNTIME_DIR}/bus" ]; then
        bus="unix:path=${RUNTIME_DIR}/bus"
    fi
    if [ -n "$bus" ]; then
        set -- --session-bus "$bus" "$@"
    fi

    # Wayland: resolve the socket to an absolute path. libwayland connects
    # straight to it when WAYLAND_DISPLAY is absolute, so the privileged
    # process needs nothing else from the session to reach the compositor.
    socket=""
    if [ -n "${WAYLAND_DISPLAY:-}" ]; then
        case "$WAYLAND_DISPLAY" in
        /*) socket="$WAYLAND_DISPLAY" ;;
        *)  socket="${RUNTIME_DIR}/$WAYLAND_DISPLAY" ;;
        esac
        if [ -S "$socket" ]; then
            set -- --wayland-socket "$socket" "$@"
        else
            echo "bdwn-gui: Wayland socket not found ($socket), trying X11" >&2
            socket=""
        fi
    fi

    # X11, whether a real X server, XWayland or 'ssh -X': pkexec keeps
    # XAUTHORITY, but only if the session set it. Most X11 sessions leave it
    # unset, clients falling back to $HOME/.Xauthority; pkexec sets HOME to the
    # target user's home, so the privileged process would look for the cookie
    # in /root/.Xauthority, find nothing, and die on "Authorization required,
    # but no authorization protocol specified". Resolve it here, while still
    # running as the user: root then reads the file through its own
    # privileges, nothing is copied.
    if [ -z "$socket" ] && [ -n "${DISPLAY:-}" ]; then
        if [ -z "${XAUTHORITY:-}" ] && [ -f "${HOME:-}/.Xauthority" ]; then
            XAUTHORITY="${HOME}/.Xauthority"
            export XAUTHORITY
        fi
        if [ -z "${XAUTHORITY:-}" ]; then
            echo "bdwn-gui: no X authority file found (XAUTHORITY unset, no" >&2
            echo "  ${HOME:-?}/.Xauthority): the privileged process may not be" >&2
            echo "  allowed to open $DISPLAY" >&2
        fi
    fi

    exec pkexec /usr/bin/bdwn-gui "$@"
fi

# Privileged branch. Pick up what the unprivileged wrapper handed over: the
# socket belongs to the session of the user who just authenticated for this
# action, and running the application as root is exactly what the action
# grants, so nothing is gained by pointing it elsewhere.
while [ $# -gt 0 ]; do
    case "$1" in
    --wayland-socket)
        shift
        [ $# -gt 0 ] || die "--wayland-socket needs a path"
        [ -S "$1" ] || die "not a socket: $1"
        WAYLAND_DISPLAY="$1"
        export WAYLAND_DISPLAY
        ;;
    --session-bus)
        shift
        [ $# -gt 0 ] || die "--session-bus needs an address"
        DBUS_SESSION_BUS_ADDRESS="$1"
        export DBUS_SESSION_BUS_ADDRESS
        ;;
    *) break ;;
    esac
    shift
done

# GLib expects a runtime directory and warns on every start without one.
if [ -z "${XDG_RUNTIME_DIR:-}" ]; then
    install -d -o root -g root -m 0700 "$ROOT_RUNTIME_DIR"
    XDG_RUNTIME_DIR="$ROOT_RUNTIME_DIR"
    export XDG_RUNTIME_DIR
fi

exec python3 -m bdwn_gui "$@"
