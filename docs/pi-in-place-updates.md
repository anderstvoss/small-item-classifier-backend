# In-place updates on a deployed Raspberry Pi

This appliance has a **root-owned updater outside the application's virtual
environment**. A failed application upgrade must not overwrite the updater.
It retrieves a configured **exact branch or tag** over Git, stages a full
checkout and per-commit venv, verifies imports/dependencies/config, switches a
symlink, and confirms a running camera/classifier by a fresh PID-bound marker.
If activation fails it restores the previous release. A persistent transaction
journal also restores the old symlink after power loss during a version switch.

This is **application-only**: apt/kernel/bootloader/partition changes are not
rolled back. MCU firmware is not updated. This feature is pre-hardware-validation.

## Build-host-driven updates over SSH (Pi has no Internet)

Use `python3 scripts/deploy-pi-ssh.py USER@PI --ack-idle` from an authenticated
Linux/WSL2 checkout with Python build prerequisites. It fast-forward pulls on
the host, creates a platform-independent wheel and deploys it over SSH without
requiring Git, GitHub or package downloads on the Pi. The new release uses the
**same lock, journal, current/previous symlinks, readiness test, rollback and
persistent configuration paths** as the online updater. A versioned appliance
installation and operator-confirmed idle MCU are required. See the
[offline SSH deployment guide](offline-ssh-deploy.md) for setup, exact commands,
limits and recovery. The original on-Pi `classifier-update apply` workflow
is unchanged.

## Layout

- `/opt/small-item-classifier/releases/image-seed/`: initial installed image code and venv
- `/opt/small-item-classifier/releases/<40-character-SHA>/`: verified source and venv
- `/opt/small-item-classifier/current`: live symlink, used by classifier service
- `/opt/small-item-classifier/previous`: last known-good release for rollback
- `/usr/local/sbin/classifier-update`: standalone Python-standard-library updater
- `/etc/small-item-classifier/config.yaml`: persistent machine configuration
- `/etc/small-item-classifier/updater.json`: GitHub source/auth/update settings
- `/var/lib/small-item-classifier/profiles/`: persistent color/bin/lighting profiles
- `/var/lib/small-item-classifier/update-state.json`: root-owned update journal/history
- `/run/small-item-classifier/classifier-ready.json`: volatile, PID-bound camera-ready marker

Deployments **never overwrite** machine YAML or saved JSON profiles. When
using a color/bin JSON profile, configure its permanent path in the classifier
service's local systemd override, not inside a checked-out release. Manual
configuration-schema migration is required if an incompatible change ships:
the updater validates current YAML but does not rewrite user profiles.

The boot GPIO service is separate and uses the active release's interpreter
on startup; it is not stopped by application activation. The MCU must
independently treat a missing classifier heartbeat/READY as **stop/reject**.

## One-time bootstrap on an already flashed image (no reflash)

If the Pi was flashed **before** the versioned-image changes, it still runs
from `/opt/classifier-app` and `/opt/classifier-venv`. Once this updater PR
is merged, clone the updated repository to a temporary path on the Pi using
Git/gh credentials you already control, then execute:

```bash
cd ~/small-item-classifier-backend
sudo bash scripts/bootstrap-inplace-updater.sh
sudo classifier-update status
```

The bootstrap copies (does not move) the existing application to
`releases/image-seed`, creates a new venv, installs the standalone updater
and recovery units, and updates existing classifier/boot systemd ExecStart
paths **in place**, preserving local custom unit arguments and drop-ins.
It does not overwrite user YAML/JSON configuration or enable automatic
installation. Old application/venv paths and root-owned backups of both unit
files are retained. If the service switch fails it attempts to restore those
original unit files. Because the old runtime may not emit the new readiness
marker, this bootstrap checks the old service's systemd active state; the
first subsequent GitHub application update uses the stricter readiness marker.

**Only run this on a supported existing Pi image**, not on a desktop or
against an unrelated systemd installation. The script refuses unrecognized
legacy service paths. A test on physical hardware is still necessary before
relying on it for field recovery.

## Repository access and authentication

For a public source repository, use the default HTTPS URL, `auth: "git"`,
and `token_file: null`; no credentials are required. For a private checkout,
choose one of the following methods and provision access after installation.
Never bundle credentials in an image or commit them to GitHub.

### Option A: GitHub CLI read-only token

Install `gh` from your distro's supported package source and create a
fine-grained token with **Contents: read-only** access to this one repository.
Write it to a root-owned 0600 file, using an editor that does not echo the
secret to shell history:

```bash
sudo install -d -m 0700 /etc/small-item-classifier/auth
sudo install -m 0600 /dev/null /etc/small-item-classifier/auth/github-token
sudoedit /etc/small-item-classifier/auth/github-token
sudoedit /etc/small-item-classifier/updater.json
```

Set the following settings (retain all other JSON properties):

```json
{
  "repo_url": "https://github.com/anderstvoss/small-item-classifier-backend.git",
  "auth": "gh",
  "token_file": "/etc/small-item-classifier/auth/github-token",
  "ref": "refs/heads/main"
}
```

The updater supplies the token to `gh auth git-credential` through
`GH_TOKEN` for each Git subprocess. The token is never placed in a Git URL
or command-line argument. Rotate/revoke it in GitHub when necessary.

### Option B: read-only SSH deploy key

Generate a distinct SSH private key on the Pi, register its **public** half
as a read-only deploy key in GitHub repository settings, and configure root's
SSH host-key verification using GitHub's published SSH host-key fingerprints.
Do not disable host-key checking. Configure `repo_url` as
`git@github.com:anderstvoss/small-item-classifier-backend.git`,
`auth: "git"`, and configure the noninteractive Git/SSH environment to select
that private key. Never put the key inside a release checkout.

For a public repository, `auth: "git"` with the original HTTPS URL requires
no GitHub CLI or token.

## Hardware commissioning OS migration

For an already flashed Pi 4, the application updater does not copy new boot
firmware settings or udev rules into the OS. From a trusted, authenticated
checkout of the same revision that will be deployed, physically idle or
disconnect the MCU/motors, close the desktop GUI, then run:

```bash
sudo bash scripts/install-pi-hardware.sh --ack-idle
sudo reboot
```

This stops the classifier, installs the diagnostic packages and udev rules,
sets the 500 MHz core clock (with a boot configuration backup if changed),
and attempts to provision the device-tree-matched `/dev/serial0` alias.
The existing image settings, network configuration, YAML and profiles are
not replaced. Exact known one-line temporary UART/SPI rules are archived
under /var/backups/sic-udev.*; unknown rules are preserved and reported.
A UART fallback is retired only when its old device matches the actual
firmware alias. User launchers and boot backups are preserved. Check the clock, UART alias and SPI permissions after reboot.
The migration is supervised; OS changes are not part of application rollback.
`--skip-apt` is available for an isolated Ethernet installation, but leaves
new diagnostic packages uninstalled.

Use the existing updater with an explicitly selected branch/tag afterwards.
To test a branch without modifying the normal updater configuration, copy
`/etc/small-item-classifier/updater.json` into a separate root-owned 0600 JSON
file and change its `ref` to the fully-qualified test ref. Use
`sudo classifier-update --config /path/to/test.json check` and
`sudo classifier-update --config /path/to/test.json apply --ack-idle`.
Both the Git checkout and updater must be able to access the selected repository.
The updater runs as root and needs its own authentication if the source is private.
Close any GUI that owns the camera or SPI before activating. Runtime health
checks remain enabled; if camera or UART initialization fails, the updater
rolls back rather than marking an untested candidate operational.

## Manual update and rollback

```bash
sudo classifier-update status
sudo classifier-update check
# Physically confirm the MCU is not driving any motors and sorting is halted:
sudo classifier-update apply --ack-idle
sudo classifier-update history
# To restore the previous deployed version, again confirm motors are idle:
sudo classifier-update rollback --ack-idle
```

`--ack-idle` is an **operator assertion**, not automatic proof of MCU state.
An install stops classifier heartbeats and restarts the classifier service.
The MCU must reject motion if classifier READY/heartbeats expire. Never run an
update during a sort cycle. Until an explicit MCU idle handshake is added,
**automatic installation is not implemented**.

A failed activation tries to stop the candidate, restore the old `current`
link and start the old service. The command exits nonzero. The updater requires
a fresh `classifier-ready.json` marker from the **new service MainPID**;
`systemctl is-active` alone is not sufficient. Without camera/UART hardware,
this check will generally fail and trigger rollback. The old release is not
uninstalled. Check logs with:

```bash
sudo journalctl -u small-item-classifier.service -n 100 --no-pager
sudo journalctl -u small-item-updater-recover.service --no-pager
```

If power fails after the journal marks an activation pending, the boot
`small-item-updater-recover.service` restores the previous symlink **before**
normal classifier startup. The standalone recovery command is:

```bash
sudo classifier-update recover
```

`recover` intentionally leaves service startup to systemd. It can be safely
invoked repeatedly when no transaction is pending.

## Scheduled checking (disabled by default)

After providing authentication, enable **checks only**:

```bash
sudo systemctl enable --now small-item-updater-check.timer
systemctl list-timers small-item-updater-check.timer
```

The timer checks the upstream revision 10 minutes after boot and every 12
hours thereafter. It does **not** install updates or stop the classifier.
A future version can add MCU-authorized maintenance windows and safe
automatic installation.

## Dependency and rebuild behavior

Each distinct Git commit gets its own venv with `--system-site-packages`.
The updater stages code while the existing classifier keeps running, then:

1. Runs `pip install --no-deps --no-build-isolation <release>` by default.
2. Imports mandatory runtime modules (NumPy, OpenCV, serial, YAML), parses persistent machine YAML and compiles code; APT OpenCV need not have the `opencv-python-headless` pip distribution name.
3. With `install_dependencies: true`, resolves Python requirements using pip and also runs `pip check`.
4. Records the installed commit and switches only after successful preparation.

This rebuilds the application per commit without reinstalling system-managed
NumPy/OpenCV/Picamera2 or compiling the full OS image. If a new Python
requirement is not present on the Pi, staging fails **before downtime**.
For compatible Python-wheel dependencies, set
`"install_dependencies": true` to allow pip to resolve/install dependencies
into the new venv (may use more disk/time; binary ARM wheel availability
varies). Dependencies managed by APT remain a separate, supervised OS task.

Ref `refs/heads/main` follows development commits. For a fixed release,
use `refs/tags/vX.Y.Z` (annotated tags are peeled to the commit).
The updater rejects a ref which changes between remote lookup and fetch.
Do not point it at untrusted branches: installing a release runs that
repository's Python packaging code as root during staging.

## Scope and recovery limitations

- Older flashed images with `/opt/classifier-app` and
  `/opt/classifier-venv` need the documented one-time supervised bootstrap
  before using `classifier-update`; this does not require reflashing.
- The first image is identified as `image-seed`, not as a Git commit. The
  first update fetches the configured revision even if its code is identical.
- Existing YAML and JSON profile files are preserved; automatic schema/data
  migrations are intentionally **not** implemented in this initial release.
- Failures during software preparation leave the currently running classifier
  untouched. Power failure during preparation can leave an unused incomplete
  release, which is deleted/rebuilt on retry.
- Hardware health (CSI, UART, LED timing, motor safety) still needs direct Pi
  and MCU testing. Host-only test runs cannot prove physical machine safety.

## Host UART alias migration (Pi 4)

The application updater does not automatically apply rootfs overlay or
replace local host configuration. On an existing Pi 4 missing the primary
UART alias, obtain the trusted updated source and, with the machine idle,
run `sudo bash scripts/install-uart-alias.sh` from that checkout before
activation. It verifies the device-tree primary UART matches ttyAMA0,
refuses conflicting rules or alias targets, and triggers only ttyAMA0.
If firmware has not yet enabled the primary PL011 UART, follow the
commissioning guide first. No application rollback removes this host fix.
