# bdwn-server (backup server side)

Server-side tooling for bdwn, shipped as the `bdwn-server` Debian package:

- `bdwn-setup-backup-user` locks down SSH users on the repository server so
  they can only receive bdwn (restic) backups over SFTP, chrooted to a shared
  jail with one private directory per client server.
- `bdwn-export` mirrors those repositories onto an external device with rsync,
  for an offline copy kept out of the building.
- `bdwn-webui` serves a read-only status page showing the state, the size and
  the last snapshot date of every repository, plus a JSON and a Prometheus
  endpoint.

The users get no interactive shell, no command execution and no forwarding of
any kind. Access is confined to a chroot jail. Note this is not literally
"upload-only": restic needs read, write and delete inside the repository to
create snapshots and prune old ones. The lockdown restricts *where* the client
can act (its own dir in the jail), not the SFTP operations it can perform
there.

The client side lives in [../README.md](../README.md): installing the `bdwn`
package on a machine to back up, `bdwn.conf`, retention and restoring.

## Install

```sh
apt install ./bdwn-server_*.deb
```

`bdwn-server` is built from the same source tree as the `bdwn` client,
`bdwn-gui` and `bdwn-libvirt` (`make deb` produces the four `.deb` files). It
does **not** depend on `bdwn`: a backup server need not be a backup client.
Its dependencies are `openssh-server`, `openssh-client`, `rsync`, `adduser`,
`python3` and `python3-jinja2`. The last two are needed by the web UI only,
which targets Python 3.12 or newer: `bdwn-setup-backup-user` and
`bdwn-export` are POSIX shell and need no Python at all.

What the package installs:

| Path                                            | Purpose                                             |
| ----------------------------------------------- | --------------------------------------------------- |
| `/usr/bin/bdwn-setup-backup-user`               | Creates one SFTP-only chrooted user per backup client |
| `/usr/bin/bdwn-export`                          | Mirrors the repositories onto an external device      |
| `/usr/bin/bdwn-webui`                           | Status web UI (wrapper around `python3 -m bdwn_webui`) |
| `/usr/lib/python3/dist-packages/bdwn_webui/`    | Python module of the web UI, with its HTML template and the inlined refresh script |
| `/usr/share/bdwn-server/bdwn-export.conf.example` | Shipped example, source of the seeded config        |
| `/usr/share/bdwn-server/bdwn-webui.conf.example`  | Shipped example, source of the seeded web UI config |
| `/usr/share/bdwn-server/sshd_bdwn-backup.conf.example` | Reference copy of the sshd drop-in, for review only |
| `/usr/share/bdwn-server/webui-tcp-dropin.conf.example` | systemd drop-in to let the web UI listen on TCP |
| `/usr/share/bdwn-server/nginx-bdwn-webui.conf.example` | Reverse proxy for the web UI (TLS, auth, rate limit) |
| `/lib/systemd/system/bdwn-export.service`       | Oneshot export service (no argument)                  |
| `/lib/systemd/system/bdwn-export.timer`         | Weekly export timer, **not** enabled by the package   |
| `/lib/systemd/system/bdwn-webui.service`        | Status web UI service, **not** enabled by the package |

The `postinst` creates `/etc/bdwn` (`0700` root:root, shared with the `bdwn`
client package when both are installed) and seeds
`/etc/bdwn/bdwn-export.conf` (`0600` root:root) and
`/etc/bdwn/bdwn-webui.conf` (`0640` root:bdwn-webui) from the examples on
first install only. It creates the `bdwn-webui` system user and group that
run the web UI. It reloads systemd but enables nothing: the export timer only
makes sense when the external device stays plugged in, and the web UI is
started once its config suits you. On an upgrade it also runs
`systemctl try-restart bdwn-webui`, which loads the new code if, and only if,
the web UI was already running - that restart is the only visible effect of an
`apt upgrade` on a running service here. It then prints a numbered "Next steps"
block summarising the setup (sshd `Include` line, `bdwn-setup-backup-user`,
nftables rule, export, timer, web UI).

Neither config file is a dpkg conffile: they are seeded once and never
touched again, so a later upgrade cannot prompt about them and cannot add a
new key to them either. After upgrading, diff them against the shipped
examples to pick up what is new:

```sh
diff /etc/bdwn/bdwn-webui.conf /usr/share/bdwn-server/bdwn-webui.conf.example
diff /etc/bdwn/bdwn-export.conf /usr/share/bdwn-server/bdwn-export.conf.example
```

`apt purge bdwn-server` removes only `/etc/bdwn/bdwn-export.conf`,
`/etc/bdwn/bdwn-webui.conf` and the `bdwn-webui` user and group. The
repositories under `/backups/servers`, the backup users and the sshd drop-in
are left untouched on purpose.

Without the package, the script is still runnable straight from the source
tree as `./setup-backup-user.sh` (same behaviour, same arguments). Every
example below uses the installed command name.

## What it does

All backup clients share a single chroot jail at `/backups/servers`. Each
client server gets its own system user, named after the server, member of the
shared `bdwn` group, with a private repository dir inside the jail.

`bdwn-setup-backup-user` performs, in order (run once per client server):

1. Creates the shared system group `bdwn` if missing.
2. Creates the system user `<server-name>`, shell `/usr/sbin/nologin`, member
   of `bdwn`, home set to `/<server-name>` so SFTP lands directly in the
   server's dir after chroot.
3. Creates the chroot dir `/backups/servers` owned `root:root` mode `0755`
   (sshd refuses to chroot into a dir writable by group/others).
4. Creates the per-server repository dir `/backups/servers/<server-name>`
   owned `<server-name>:bdwn`, mode `0700`. This holds the restic repository.
   Inside the chroot it appears as `/<server-name>`.
5. Installs the client public key OUTSIDE the chroot at
   `/etc/ssh/authorized_keys/<server-name>` (owned root, read by sshd before
   chroot).
6. Installs an sshd drop-in at `/etc/ssh/sshd_config.d/bdwn-backup.conf` with a
   `Match Group bdwn` block forcing SFTP-only, chrooted, no-forwarding access.
   One block covers every server user. The block also sets `AllowGroups bdwn`
   so the backup users are accepted even on servers hardened with a global
   `AllowGroups` in `sshd_config` (see Hardening notes).
7. Runs `sshd -t` and reloads ssh.

## Requirements

- Run as `root` on the backup (repository) server.
- OpenSSH server installed and running.
- The main `sshd_config` must keep the Debian default line:

  ```
  Include /etc/ssh/sshd_config.d/*.conf
  ```

  The drop-in that `bdwn-setup-backup-user` writes there is shipped for review
  as `/usr/share/bdwn-server/sshd_bdwn-backup.conf.example`. It is a reference
  copy only: nothing installs it, the script writes the real file itself.

- The client's SSH public key, either as a file copied to this server or
  passed inline as the second argument.

## Usage

1. On the CLIENT (the machine being backed up), generate the key pair used by
   the `bdwn` user:

   ```sh
   ssh-keygen -t ed25519 -f /var/lib/bdwn/.ssh/id_ed25519
   ```

2. Copy the public key to the backup server (optional if you pass the key
   inline in step 3):

   ```sh
   scp /var/lib/bdwn/.ssh/id_ed25519.pub server:/root/id_ed25519.pub
   ```

3. On the SERVER, run the setup command as root, once per client server. The
   first argument is the server name (it becomes the SFTP user name, charset
   `a-z 0-9 _ -`, must not start with `-`). The second argument is the client
   public key, either as a path to the key file:

   ```sh
   bdwn-setup-backup-user myserver /root/id_ed25519.pub
   ```

   or as the key itself, inline (quote it):

   ```sh
   bdwn-setup-backup-user myserver "ssh-ed25519 AAAA... root@myserver"
   ```

   In both cases the key is validated with `ssh-keygen` before any change is
   made to the system; an invalid key aborts the script.

The command prints the exact `BDWN_REPO` value to set on the client when done.
Run it again with a different name and key for each additional client server.

### Verify

Three checks, before trusting the lockdown. They take a minute and they are
the only proof that the jail holds.

1. From the CLIENT, SFTP must work and land in the client's own directory:

   ```sh
   sudo -u bdwn sftp -F /var/lib/bdwn/.ssh/config backup-remote
   sftp> pwd        # /myserver
   sftp> ls /       # the other server names, none of them readable
   ```

2. From the CLIENT, an interactive SSH must **not** give a shell. This is the
   `ForceCommand internal-sftp` test, and the one that matters:

   ```sh
   sudo -u bdwn ssh -F /var/lib/bdwn/.ssh/config backup-remote
   ```

   Expected: `PTY allocation request failed` and no prompt, since the forced
   command speaks the SFTP protocol instead of running a shell. A prompt here
   means the drop-in is not applied, most often because `sshd_config` lost its
   `Include /etc/ssh/sshd_config.d/*.conf` line.

3. On the SERVER, ask sshd what it will actually apply to that user. The
   `Match` block is only evaluated for a given user, host and address, so the
   three have to be given:

   ```sh
   sshd -T -C user=myserver,host=backup.example.com,addr=192.168.7.10 \
       | grep -E 'chrootdirectory|forcecommand|allowgroups|authorizedkeysfile'
   ```

   Expected: `chrootdirectory /backups/servers`, `forcecommand
   internal-sftp`, `allowgroups bdwn` and
   `authorizedkeysfile /etc/ssh/authorized_keys/%u`. An empty output means the
   block does not match this user.

## Resulting layout

Default values (`BACKUP_GROUP=bdwn`, `CHROOT_BASE=/backups/servers`), for a
server named `myserver`:

| Path                                  | Owner           | Mode   | Purpose                                             |
| ------------------------------------- | --------------- | ------ | --------------------------------------------------- |
| `/backups/servers`                    | `root:root`     | `0755` | Shared chroot dir for all backup users. Must not be group/other writable. |
| `/backups/servers/myserver`           | `myserver:bdwn` | `0700` | Restic repository, private to its user. Seen as `/myserver` inside the jail. |
| `/etc/ssh/authorized_keys`            | `root:root`     | `0755` | Directory holding one key file per client, outside the chroot. |
| `/etc/ssh/authorized_keys/myserver`   | `root:root`     | `0644` | Client public key, kept outside the chroot.         |
| `/etc/ssh/sshd_config.d/bdwn-backup.conf` | `root:root` | `0644` | sshd `Match Group` drop-in, shared by all users.    |

### Rotating or removing a client key

`bdwn-setup-backup-user` is idempotent and rewrites
`/etc/ssh/authorized_keys/<name>` on every run. Rotating a key is therefore
the same command again with the new public key; the user, the repository and
the drop-in are left as they are, and the old key stops working at once.

```sh
bdwn-setup-backup-user myserver /root/new_id_ed25519.pub
```

Revoking a client is **not** covered: the package ships no tool that removes a
backup user. Nothing deletes the system user, its key file, its entry in the
`bdwn` group or its repository, and the drop-in covers the whole group rather
than one user, so there is nothing to take out of it either. Decommissioning a
client is a manual operation, to be decided case by case, starting with its
key file in `/etc/ssh/authorized_keys/`.

Rebuilding a repository server: what must be preserved is the content of
`/backups/servers`, the repositories themselves. The users, the group and the
sshd drop-in are all recreated by running `bdwn-setup-backup-user` once per
client, provided the client public keys under `/etc/ssh/authorized_keys/` were
kept too (they are the only thing not derivable from the clients).

## Client-side settings

Because of the shared chroot, the repository root the client sees is
`/<server-name>`, not the absolute path on the server. In
`/etc/bdwn/bdwn.conf` on the client:

```sh
BDWN_REPO="sftp:backup-remote:/myserver"
```

And the matching `Host` entry in `/var/lib/bdwn/.ssh/config` (`User` is the
server name):

```sshconfig
Host backup-remote
    HostName backup.example.com
    Port 22
    User myserver
    IdentityFile /var/lib/bdwn/.ssh/id_ed25519
    IdentitiesOnly yes
```

Record the server host key so restic can connect non-interactively (run as root
on the client):

```sh
ssh-keyscan -p 22 backup.example.com >> /var/lib/bdwn/.ssh/known_hosts
chown bdwn:bdwn /var/lib/bdwn/.ssh/known_hosts
chmod 0600 /var/lib/bdwn/.ssh/known_hosts
```

## Tunables

Override via environment variables when running `bdwn-setup-backup-user`:

| Variable       | Default            | Meaning                                        |
| -------------- | ------------------ | ---------------------------------------------- |
| `BACKUP_GROUP` | `bdwn`             | Shared system group for all backup users.      |
| `CHROOT_BASE`  | `/backups/servers` | Shared chroot jail holding the per-server dirs.|

Example:

```sh
CHROOT_BASE=/data/backups bdwn-setup-backup-user myserver id_ed25519.pub
```

## Export to an external device

`bdwn-export [--target DIR] [SERVER...]` mirrors the per-client restic
repositories held in the chroot jail onto an external device, with
`rsync -a --delete --stats`, one subdirectory per client. Run it as root **on
the backup server** (it may mount a device and reads every repository).

No passphrase is involved: rsync copies bytes. The backup server never holds
the client passphrases and does not need them to make the offline copy.

With no `SERVER` argument, every repository under the jail is mirrored. Name
one or more servers to mirror only those. `bdwn-export` refuses unknown names,
names outside the charset `a-z 0-9 _ -`, and directories holding no restic
`config` file.

After the copy it runs `sync` and prints the restore command.

### With a device you mount yourself

`--target DIR` uses a directory you mounted. The directory must **already** be
a mount point, otherwise `bdwn-export` refuses to run (guard against mirroring
onto the root filesystem). You unmount it yourself too:

```sh
mount /dev/sdb1 /mnt/usb
bdwn-export --target /mnt/usb                  # every repository
bdwn-export --target /mnt/usb myserver other   # only these two
umount /mnt/usb
```

### With a device bdwn-export mounts itself

Without `--target`, `BDWN_EXPORT_UUID` must be set in
`/etc/bdwn/bdwn-export.conf`. `bdwn-export` mounts
`/dev/disk/by-uuid/<UUID>` on `BDWN_EXPORT_MOUNT`, mirrors, then unmounts,
including when the export fails. A mount point already mounted is left
mounted:

```sh
lsblk -o NAME,SIZE,FSTYPE,UUID          # find the UUID of the external device

cat >> /etc/bdwn/bdwn-export.conf <<'EOF'
BDWN_EXPORT_UUID="1234abcd-56ef-78ab-90cd-1234567890ab"
EOF

bdwn-export                             # mount, mirror, unmount
```

### Export configuration

`/etc/bdwn/bdwn-export.conf` is plain shell syntax (sourced by
`bdwn-export`), so use no spaces around `=`. Every key is optional, and so is
the file itself. It holds no passphrase.

| Variable             | Default             | Meaning                                                                                       |
| -------------------- | ------------------- | --------------------------------------------------------------------------------------------- |
| `BDWN_SERVER_ROOT`   | `/backups/servers`  | Chroot jail holding one repository per client. Must match `CHROOT_BASE` if you changed it.     |
| `BDWN_EXPORT_UUID`   | unset               | Filesystem UUID of the external device. Required only when `bdwn-export` runs without `--target`. |
| `BDWN_EXPORT_MOUNT`  | `/mnt/bdwn-export`  | Mount point used for `BDWN_EXPORT_UUID`.                                                       |
| `BDWN_EXPORT_SUBDIR` | `bdwn-repos`        | Directory created on the device to hold the repositories.                                     |

The environment variable `BDWN_EXPORT_CONFIG` overrides the config file path:

```sh
BDWN_EXPORT_CONFIG=/etc/bdwn/export-usb.conf bdwn-export
```

Keep these files in `/etc/bdwn`. A config that cannot be read is not an error,
the defaults just apply, and `bdwn-export.service` runs with
`ProtectHome=yes`: a path under `/root` would be silently ignored when the
export runs from the unit, and the wrong jail mirrored.

### Destination layout

On the device, for `BDWN_EXPORT_MOUNT=/mnt/bdwn-export`, the default subdir
and a client named `myserver`:

| Path                                    | Mode   | Purpose                                             |
| --------------------------------------- | ------ | --------------------------------------------------- |
| `/mnt/bdwn-export/bdwn-repos`           | `0700` | Root of the mirror on the device.                   |
| `/mnt/bdwn-export/bdwn-repos/myserver`  | `0700` | Byte-for-byte copy of that client's restic repository. |

Each copy is a standalone restic repository. Restore from it later, on any
machine with restic, using that client's own passphrase (restic prompts for
it):

```sh
restic -r /mnt/bdwn-export/bdwn-repos/myserver restore latest --target /tmp/restore
```

### Timer

`bdwn-export.service` is a oneshot unit calling `/usr/bin/bdwn-export` with no
argument, so it mirrors every repository and **requires** `BDWN_EXPORT_UUID`
to be set.

The unit sets neither `User=` nor `Group=`, so it runs as **root**, unlike
every other bdwn unit. `bdwn-export` demands it: mounting the device and
reading repositories that are `0700` and owned by each client leaves no other
option. The privilege is deliberate and is offset by the sandbox described
below.

`bdwn-export.timer` is weekly (`Persistent=true`,
`RandomizedDelaySec=900`) and disabled by default. Enable it only if the
external device stays permanently plugged in:

```sh
systemctl enable --now bdwn-export.timer
journalctl -u bdwn-export.service
```

Mounting needs the `@mount` syscalls and a writable mount point, so
`bdwn-export.service` is deliberately less sandboxed than `bdwn.service`: no
`ProtectSystem`, no `SystemCallFilter`. It still keeps `ProtectHome=yes`
(which also gives it a private mount namespace, so the mount is torn down with
the unit even if `bdwn-export` is killed), `PrivateNetwork=yes`,
`RestrictAddressFamilies=AF_UNIX`, `NoNewPrivileges=yes`,
`ProtectKernelModules`/`ProtectKernelLogs`/`ProtectControlGroups`,
`ProtectClock`, `ProtectHostname`, `ProtectProc=invisible`, `ProcSubset=pid`,
`RestrictRealtime`, `RestrictSUIDSGID`, `LockPersonality`,
`MemoryDenyWriteExecute`, `RemoveIPC`, `UMask=0077` and
`KeyringMode=private`.

### Caveats

- `--delete` makes the destination a mirror, not an archive: a repository
  pruned or lost on the server loses the same data on the device at the next
  export.
- Server names come from directory names under `BDWN_SERVER_ROOT`, so a
  directory that is not a restic repository (no `config` file) aborts the run
  when named explicitly.
- The mirror is unencrypted only in the sense that `bdwn-export` adds nothing:
  the restic repositories themselves stay encrypted with each client's
  passphrase, which is not stored anywhere on the backup server. Lose a client
  passphrase and its copy on the device is unreadable.

## Status web UI

`bdwn-webui` serves one read-only page listing every repository under the
jail, or under each jail when there are several: state, size, number of
snapshots, date of the last one. It is meant to answer the only question a
backup server is really asked: did every client push last night, and how much
does it weigh.

It never opens a repository. The repositories are encrypted and this server
holds no passphrase, so everything on the page comes from the filesystem:

| Shown                | Read from                                              |
| -------------------- | ------------------------------------------------------ |
| Repository size      | Sum of the file sizes under `<jail>/<server>/`          |
| Number of files      | Files counted while walking `<jail>/<server>/`          |
| Last backup          | mtime of the newest file in `<jail>/<server>/snapshots/` |
| Age                  | Time elapsed since that mtime                           |
| Number of snapshots  | Number of files in `<jail>/<server>/snapshots/`         |
| `[busy]` marker      | A file in `<jail>/<server>/locks/`, so restic is running (or a lock was left behind by a crash) |
| Volume usage         | `statvfs` on each jail, one tile per filesystem          |
| Free space           | Same                                                    |

What it can **not** show, by construction: the list of backed up files, the
snapshot tags or hosts, and whether the data is sound (`restic check`). All of
these need the client's passphrase, which never reaches this server. Restoring
still happens on the client, or on any machine holding the passphrase.

Each repository gets one of these states. The first column is the value
`/api/status` and the `status=` label of `bdwn_repo_status` carry; the second
is the wording shown on the page. Machine consumers must match on the first
one:

| API and metrics  | On the page   | Meaning                                                 |
| ---------------- | ------------- | ------------------------------------------------------- |
| `ok`             | `ok`          | Last snapshot newer than `BDWN_WEBUI_STALE_HOURS` (default 26h) |
| `late`           | `late`        | Older than that, but newer than `BDWN_WEBUI_CRITICAL_HOURS` (default 72h) |
| `stale`          | `stale`       | Older than `BDWN_WEBUI_CRITICAL_HOURS`: this client stopped backing up |
| `empty`          | `no snapshot` | Repository initialised, no snapshot in it yet            |
| `uninitialized`  | `no repo`     | User declared by `bdwn-setup-backup-user`, restic never ran |
| `unreadable`     | `error`       | The directory could not be read                          |

### Several jails

Repositories spread over more than one filesystem are listed on the same
page: give `BDWN_SERVER_ROOT` every jail, space separated, exactly as the
client config lists `BACKUP_PATHS`.

```sh
BDWN_SERVER_ROOT="/backups/servers /mnt/tank/servers"
```

What changes with more than one jail:

- The table gains a `jail` column, and the header lists every configured jail.
- Two jails may hold a repository of the **same server name**: they are two
  distinct lines, told apart by their jail. In `/metrics` they are two
  distinct series, since every repository metric carries both a `server` and
  a `root` label.
- One volume tile per **filesystem**, not per jail: two jails on the same
  filesystem are reported once.
- A jail that cannot be read (unmounted disk, typo) shows as a red banner at
  the top of the page and does not stop the others from being scanned.

Note that `bdwn-export` still mirrors a single jail per run, the one in
`BDWN_SERVER_ROOT` from `/etc/bdwn/bdwn-export.conf`. With several jails, run
it once per jail with `BDWN_EXPORT_CONFIG` pointing at a config file per jail.
Keep those files in `/etc/bdwn`: `bdwn-export.service` runs with
`ProtectHome=yes`, so a config under `/root` is invisible to it, and an
unreadable config is not an error (the defaults apply) - the service would
silently export the wrong jail.

Under a jail, only directories whose name matches `a-z 0-9 _ -` (not starting
with `-`, the charset of the server user names) are scanned, and symbolic
links are skipped. A repository dropped by hand in a directory named anything
else is simply absent from the page, with no message anywhere.

### Start it and reach it

By default it listens on the unix socket `/run/bdwn-webui/bdwn-webui.sock`,
which exposes nothing on the network:

```sh
systemctl enable --now bdwn-webui
journalctl -u bdwn-webui
```

Read it from a workstation over SSH, with no proxy and no open port (OpenSSH
forwards a local port to a remote unix socket):

```sh
ssh -L 8080:/run/bdwn-webui/bdwn-webui.sock root@backup-server
```

then open `http://localhost:8080/`. Straight from the server:

```sh
curl --unix-socket /run/bdwn-webui/bdwn-webui.sock http://localhost/api/status
```

### Behind a reverse proxy

The page has **no authentication of its own**. Anything beyond the unix socket
(TCP, reverse proxy) must be protected by the proxy or the network. A complete
nginx server block is shipped with the package: TLS, network allowlist, basic
auth (or client certificates), rate limiting, `/metrics` restricted to the
scraper, everything else answering 404.

```sh
cp /usr/share/bdwn-server/nginx-bdwn-webui.conf.example \
   /etc/nginx/sites-available/bdwn-webui
# Adapt: listen address, server_name, certificates, the allowed networks of
# the server block, and the "allow" of "location = /metrics", where auth_basic
# is turned off so the scraper needs no password. Left as shipped, that single
# address either locks your Prometheus out of /metrics, or opens /metrics
# without any authentication to a machine that is not yours.
adduser www-data bdwn-webui                # the socket is 0660 bdwn-webui:bdwn-webui
apt install apache2-utils
htpasswd -B -c /etc/nginx/bdwn-webui.htpasswd admin
chown root:www-data /etc/nginx/bdwn-webui.htpasswd
chmod 0640 /etc/nginx/bdwn-webui.htpasswd

# TLS: the server block expects a certificate and a key at these exact paths.
# Put yours there, or point ssl_certificate / ssl_certificate_key at the ones
# already installed on this host. Without this step nginx -t fails.
install -m 0644 -o root -g root mycert.crt /etc/ssl/certs/bdwn-webui.crt
install -m 0640 -o root -g root mycert.key /etc/ssl/private/bdwn-webui.key

ln -s ../sites-available/bdwn-webui /etc/nginx/sites-enabled/
nginx -t && systemctl reload nginx
```

Matching nftables rule, with `<interface>` and `<server-ip>` replaced by the
ones facing the allowed network:

```nft
iifname "<interface>" ip daddr <server-ip> ip saddr 192.168.7.0/24 \
    tcp dport 443 ct state new counter accept comment "bdwn-webui"
```

Two things not to miss:

- `adduser www-data bdwn-webui` is **required**, otherwise nginx answers 502:
  the socket is `0660`, not `0666`. The runtime directory holding it is
  `0750 bdwn-webui:bdwn-webui` (`RuntimeDirectoryMode`), so that group
  membership is also what lets nginx traverse `/run/bdwn-webui` at all.
- Do not add `X-Frame-Options` or a `Content-Security-Policy` in the proxy.
  `add_header` does not replace the header sent by bdwn-webui, it duplicates
  it, and a browser given two `Content-Security-Policy` headers applies the
  intersection of both, which breaks the page. The shipped example only adds
  HSTS, which the application cannot know about.

### Listening on TCP instead

Set `BDWN_WEBUI_LISTEN` to a `host:port` and install the shipped drop-in, which
gives the unit the network stack its default sandbox denies:

```sh
install -d -m 0755 /etc/systemd/system/bdwn-webui.service.d
cp /usr/share/bdwn-server/webui-tcp-dropin.conf.example \
   /etc/systemd/system/bdwn-webui.service.d/tcp.conf
sed -i 's|^# BDWN_WEBUI_LISTEN="127.0.0.1:8080"|BDWN_WEBUI_LISTEN="127.0.0.1:8080"|' \
   /etc/bdwn/bdwn-webui.conf
systemctl daemon-reload && systemctl restart bdwn-webui
```

Use a port above 1024: the service holds no `CAP_NET_BIND_SERVICE`.

A loopback address is expected here, with the proxy in front of it. Nothing
checks that: `0.0.0.0` and `[::]` are accepted without a word of warning, and
publish a page that has no authentication of its own straight onto the
network.

### Endpoints

| Route            | Content                                                          |
| ---------------- | ----------------------------------------------------------------- |
| `/`              | The status page. Reloads itself on a fixed interval derived from `BDWN_WEBUI_CACHE_TTL`, clamped to 30-600 s |
| `/?refresh=1`    | Same page, forcing a fresh scan instead of the cached report        |
| `/api/status`    | The same report as JSON (totals, volumes, one object per repository) |
| `/metrics`       | The same report in the Prometheus text format                      |

The **refresh** button at the top right of the page points to `/?refresh=1`
and spins a wheel while the answer is being built. Two scans forced this way
are never closer than 10 seconds apart, whatever the button is subjected to;
the automatic reload of the page always uses the cached path. `?refresh=1`
works on `/api/status` too. Only the presence of the parameter is tested, so
`?refresh=0` and `?refresh=` force a scan just the same. `/metrics` ignores it
and always serves the cached report, so a scrape never triggers a scan.

The button is the only reason the page carries a script: about 17 lines,
inlined, setting a class on `click` and removing it on `pageshow`, so that
coming back through the browser cache does not leave the wheel spinning
forever. The `Content-Security-Policy` pins its sha256 hash, so the policy is
as tight as it was with no script at all, and the button still works (without
the wheel) if scripts are blocked.

Only `GET` and `HEAD` are served; anything else is refused. Scraping
`/metrics` gives alerting on backups that stopped arriving, again without any
passphrase:

```yaml
# Backup missing for more than three days
- alert: BdwnRepositoryStale
  expr: time() - bdwn_repo_last_snapshot_timestamp_seconds > 3 * 86400
  labels: { severity: warning }

# No snapshot at all, or nothing readable: the rule above has no series here
- alert: BdwnRepositoryWithoutSnapshot
  expr: bdwn_repo_status{status=~"empty|uninitialized|unreadable"} == 1
  labels: { severity: warning }
```

Both rules are needed. `bdwn_repo_last_snapshot_timestamp_seconds` is only
emitted for a repository that holds at least one snapshot, so the first rule
never fires on the two worst cases: a repository initialised but still empty,
and a client whose restic has never run. Those only ever show up in
`bdwn_repo_status`.

Exported metrics: `bdwn_repo_size_bytes`, `bdwn_repo_files`,
`bdwn_repo_snapshots`, `bdwn_repo_locks`,
`bdwn_repo_last_snapshot_timestamp_seconds` (absent when the repository holds
no snapshot), `bdwn_repo_status`, `bdwn_volume_size_bytes`,
`bdwn_volume_free_bytes`, `bdwn_scan_duration_seconds` and
`bdwn_scan_timestamp_seconds`. All repository metrics carry a `server` and a
`root` label (the jail it was found in), the volume ones a `path` label, one
sample per filesystem.

`bdwn_repo_status` additionally carries a `status` label and is emitted once
per possible state, so each repository has six series: the one matching its
current state is `1`, the five others are `0`. The label values are the API
ones (`ok`, `late`, `stale`, `empty`, `uninitialized`, `unreadable`), never
the wording shown on the page.

The JSON of `/api/status` is the whole report, one object:

| Key              | Content                                                       |
| ---------------- | ------------------------------------------------------------- |
| `generated_at`   | Unix timestamp of the scan the answer comes from               |
| `scan_seconds`   | How long that scan took                                       |
| `server_roots`   | List of the configured jails, in order                        |
| `stale_hours`    | Threshold above which a repository is `late`                   |
| `critical_hours` | Threshold above which it is `stale`                            |
| `errors`         | List of messages, one per jail that could not be read          |
| `totals`         | `repositories`, `size_bytes`, `ok`, `late`, `stale`, `other` (`other` sums `empty`, `uninitialized` and `unreadable`) |
| `volumes`        | One object per filesystem: `path`, `total_bytes`, `used_bytes`, `free_bytes`, `used_percent` |
| `repositories`   | One object per repository, see below                           |

Each entry of `repositories` carries `name`, `root` (the jail it was found
in), `status` (the API value from the table above), `size_bytes`, `files`,
`snapshots`, `locks`, `last_snapshot` (Unix timestamp, `null` when there is
none), `age_seconds` (`null` likewise) and `error` (`null` unless the status
is `unreadable`). A repository is identified by the pair `name` + `root`: two
jails may hold the same server name.

### Web UI configuration

`/etc/bdwn/bdwn-webui.conf`, same plain shell syntax as the other bdwn config
files (no spaces around `=`). Every key is optional, and so is the file. It
holds no passphrase.

| Variable                   | Default                              | Meaning                                                    |
| -------------------------- | ------------------------------------ | ---------------------------------------------------------- |
| `BDWN_SERVER_ROOT`         | `/backups/servers`                   | Chroot jail holding the repositories, or several of them separated by spaces. Must match `CHROOT_BASE` if you changed it. |
| `BDWN_WEBUI_LISTEN`        | `unix:/run/bdwn-webui/bdwn-webui.sock` | Unix socket (`unix:/path`) or TCP address (`host:port`).  |
| `BDWN_WEBUI_SOCKET_MODE`   | `0660`                               | Mode of the unix socket once bound.                        |
| `BDWN_WEBUI_CACHE_TTL`     | `300`                                | Seconds a scan is kept before being redone. The page reload interval follows it, clamped to 30-600 s. |
| `BDWN_WEBUI_STALE_HOURS`   | `26`                                 | Age of the last snapshot above which a repository is `late`. |
| `BDWN_WEBUI_CRITICAL_HOURS`| `72`                                 | Age above which it is `stale`.                              |

Three things this file does not behave like a shell script about:

- `BDWN_WEBUI_CRITICAL_HOURS` lower than `BDWN_WEBUI_STALE_HOURS` is refused:
  the service does not start and exits `2`, since a repository would then be
  `stale` before being `late`.
- Unlike `bdwn-export.conf`, this file is never sourced by a shell, it is
  parsed. Only `KEY=value` lines are read: any shell construct (`export`, a
  command substitution, a conditional) is ignored, and so is an unknown key.
  A typo in a key name raises no error at all, the default silently applies.
- The same jail listed twice in `BDWN_SERVER_ROOT` is kept once, so a
  duplicate does not show every repository twice.

Command line, mostly for debugging: `--config` reads another file, `--listen`
overrides the address, `--dump` prints one report as JSON and exits,
`--version` prints the version, `-h`/`--help` the usage.

```sh
sudo bdwn-webui --dump | jq '.repositories[] | {name, status, size_bytes}'
bdwn-webui --listen 127.0.0.1:8080          # foreground, ignores the sandbox
```

Run `--dump` as root. It scans with the rights of the caller, and outside the
unit there is no `CAP_DAC_READ_SEARCH`: as an ordinary user the report comes
back empty, or `unreadable` on every repository.

Exit codes, worth knowing next to `Restart=on-failure`:

| Code | Meaning                                                              |
| ---- | -------------------------------------------------------------------- |
| `0`  | Clean stop (`SIGTERM`, `SIGINT`), or `--dump` done                     |
| `1`  | The address could not be bound: port already taken, socket directory missing |
| `2`  | Invalid configuration: a value that is not a number, an unreadable config file, or `BDWN_WEBUI_CRITICAL_HOURS` below `BDWN_WEBUI_STALE_HOURS` |

### Cost of a scan

One scan walks every file of every repository (`stat` only, nothing is read),
so it is cached for `BDWN_WEBUI_CACHE_TTL` seconds and shared by all requests
and all endpoints. The page shows how long the last scan took. On a server
holding millions of pack files, raise the TTL rather than the hardware.

### Permissions

The repositories are `0700` and owned by each backup client, so being in the
`bdwn` group is not enough to read them. The service runs as the unprivileged
`bdwn-webui` user with the single capability `CAP_DAC_READ_SEARCH`, which
bypasses read and traverse checks but grants **no write access anywhere**. The
unit hides the two files that capability has no business reaching when the
host is also a backup client (`InaccessiblePaths`): `/etc/bdwn/bdwn.conf`
(client passphrase) and `/var/lib/bdwn/.ssh`.

`AmbientCapabilities=CAP_DAC_READ_SEARCH` goes together with
`SecureBits=keep-caps`: without it the capability is dropped when systemd
switches from root to the `bdwn-webui` user, and every repository reads back
as `unreadable`.

The rest of the sandbox: `ProtectSystem=strict` (the whole filesystem is
read-only, only `/run/bdwn-webui` is writable), `PrivateNetwork=yes` with
`RestrictAddressFamilies=AF_UNIX` in the default unix-socket mode,
`NoNewPrivileges=yes`, `SystemCallFilter=@system-service` minus the dangerous
groups, `ProtectHome`, `PrivateTmp`, `PrivateDevices`, `ProtectProc=invisible`,
`ProcSubset=pid`, `RestrictNamespaces`, `MemoryDenyWriteExecute`, `UMask=0077`.

Symbolic links are never followed while scanning. A backup client owns its
directory over SFTP and could drop a link to `/` in it; following it would
report a nonsense size and read outside the jail.

## Diagnostic

A client cannot log in: read the sshd side, the reason is always logged there
(wrong key, user not in `bdwn`, chroot dir with wrong ownership, missing
`Include` line).

```sh
journalctl -u ssh --since -1h
```

When the next export runs, and how the last one ended:

```sh
systemctl list-timers bdwn-export.timer
journalctl -u bdwn-export.service -n 50
```

Health of the web UI. One line per scan is logged, and it is the signal to
look for: `scanned 4 repositories in 1.73s`. No such line since the last
restart means no request has been served yet.

```sh
systemctl status bdwn-webui
journalctl -u bdwn-webui -n 50
```

What the service sees of the repositories, without going through HTTP (run it
as root, see "Web UI configuration" above):

```sh
bdwn-webui --dump | jq '.repositories[] | {name, root, status, snapshots}'
```

The socket answers, whatever the proxy says:

```sh
curl --unix-socket /run/bdwn-webui/bdwn-webui.sock http://localhost/metrics
```

nginx answers `502` for three reasons, in decreasing order of likelihood:
`www-data` is not in the `bdwn-webui` group, the service is not running, or
the socket is absent because the service never managed to bind it (check the
journal, `bdwn-webui` exits `1` in that case).

## Hardening notes

The `Match Group bdwn` block disables the shell, PTY, and all forwarding
(`ForceCommand internal-sftp`, `PermitTTY no`, `X11Forwarding no`,
`AllowTcpForwarding no`, `AllowAgentForwarding no`, `PermitTunnel no`), so the
users can only speak SFTP inside the jail.

The block also sets `AllowGroups bdwn`. On servers hardened with a global
`AllowGroups` directive, the backup users would otherwise be rejected at login
("not allowed because none of user's groups are listed in AllowGroups"). The
drop-in is included at the top of Debian's `sshd_config` and the first obtained
value wins, so this overrides the global list for the `bdwn` group only; all
other connections keep the global policy. Caveat: if the server uses a global
`AllowUsers` directive instead, the backup users must be added to it manually,
as the drop-in cannot list them.

All server users share the same jail: they can list the top-level directory
names of the other servers, but the `0700` mode on each per-server dir stops
them from entering or reading any repository other than their own.

Optional: to protect existing snapshots against deletion (append-only style),
you would need to prevent the SFTP user from removing files in its dir, in
which case retention/prune must be disabled on the client (unset the
`BDWN_KEEP_*` values), since pruning requires delete access.
