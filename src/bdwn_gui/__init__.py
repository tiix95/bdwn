"""bdwn-gui - GTK4 desktop front end for bdwn.

Edits /etc/bdwn/bdwn.conf, runs a backup or a repository check, lists the
snapshots of the repository and restores files out of one. Everything it does
goes through the installed /usr/bin/bdwn, so the GUI holds no backup logic of
its own; it runs as root (through pkexec) because the config file holds the
restic passphrase and is readable by root only.
"""

__version__ = "0.18.0"
