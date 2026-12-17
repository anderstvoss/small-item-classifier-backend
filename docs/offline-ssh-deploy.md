# Deploy application updates to an offline Raspberry Pi over SSH

This is an alternative to the existing on-Pi `classifier-update apply` GitHub
pull/build workflow. The **build host** obtains the commit (normally via
`git pull --ff-only`), builds a universal Python wheel from a committed
source snapshot, and transfers a checksummed archive over SSH. The **Pi
does not contact GitHub, PyPI or APT**, and does not compile the application.
Only the application release changes; this is **not** an SD-card image rebuild.

## Requirements

- The Raspberry Pi 4 must already boot the versioned appliance installation
  with `/opt/small-item-classifier/current`, the
  `small-item-classifier.service` systemd unit, and a working, configured
  classifier. A native installation needs `scripts/install-pi.sh --appliance`
  plus completed hardware commissioning. See
  [in-place update prerequisites](pi-in-place-updates.md). Older unversioned
  images need the one-time supervised bootstrap first.
- The Pi requires a reachable SSH server, `sudo` for the SSH login account,
  and the existing ARM64 Python, `venv`, `pip`, Picamera2/OpenCV/serial/YAML
  dependencies. The Pi **does not require Git or Internet access** for this
  deployment.
- The host needs the repository checkout, GitHub credentials only if the source repository is private, `git`, `ssh`, `scp`, `tar`, and Python with `pip`,
  `setuptools`, and `wheel`. On Debian/Ubuntu hosts with the image build
  environment, the Python build prerequisites can be installed using:

  ```bash
  sudo apt-get install python3-pip python3-setuptools python3-wheel
  ```

  This does not rerun `rpi-image-gen` or allocate image-build filesystem
  intermediates. A Linux ARM64 or amd64 host, including WSL2 Debian, can build
  the same `py3-none-any` wheel. Native/compiled dependency wheels are **not**
  cross-built or deployed.

## Update a running, isolated Pi

1. Stop sorting, physically verify the MCU and motors are idle, and close any
   desktop GUI using the Pi camera. The flag below is an **operator
   acknowledgement**, not an MCU handshake.
2. From the **build host** inside this repository, run:

   ```bash
   python3 scripts/deploy-pi-ssh.py pi@192.168.1.50 --ack-idle
   ```

   Use your actual SSH username, address, or a named `~/.ssh/config` host.
   SSH verifies the Pi host key using its normal policy. The script uses
   `sudo` on the Pi, including an interactive password prompt if needed.
   Do not disable SSH host-key verification or open root SSH logins.
3. Inspect the result and Pi service logs:

   ```bash
   ssh pi@192.168.1.50 'sudo classifier-update status'
   ssh pi@192.168.1.50 'sudo journalctl -u small-item-classifier.service -n 80 --no-pager'
   ```

### SSH authentication and temporary files

The host opens **one authenticated OpenSSH master connection** per deployment.
All temporary-directory commands, three file transfers, activation, and cleanup
reuse that same connection via a private (0700-directory) control socket.
The first connection still validates the Pi's SSH host key normally; later
channels are batch-only and fail rather than prompting for another SSH password
if the connection drops. An independent `sudo` password prompt may still occur
if the remote account is not configured for passwordless sudo.

The installer runs with `python3 -B` so Python does not leave root-owned
`__pycache__` entries in the temporary upload directory. The script removes
only its known uploaded files and then removes the empty directory, and warns
rather than recursively deleting unexpected contents. Previously failed
deployments can leave a `/tmp/sic-deploy.*` directory; inspect its contents
before manually removing it. The control socket itself is removed when the
local deployment process exits, including on activation failure.

The host normally performs `git pull --ff-only` on the current tracked
branch, then packages **only committed files** from its resulting `HEAD`.
Tracked local changes cause the command to stop; untracked image-build
artifacts are ignored. To deploy a deliberately checked-out commit or test
branch without pulling, use:

```bash
python3 scripts/deploy-pi-ssh.py pi@192.168.1.50 --no-pull --ack-idle
```

The host transfers a single bundle and two temporary standard-library
installer scripts, invokes them using `sudo /usr/bin/python3`, and deletes
its remote temporary directory after completion. No updater executable or
credentials are permanently copied into the Pi. Because the installer uses
the same root-owned release state, activation lock, current/previous links,
readiness marker and journal as the existing updater, its rollback and
`classifier-update status` commands continue to work.

## Failure behavior and rollback

The Pi validates the archive SHA-256 checksums, archive paths, commit ID and
wheel platform tag; extracts only regular source files and directories;
creates a **new release-specific venv**; installs the prebuilt wheel with
`pip --no-index --no-deps`; then validates its installed runtime imports
and persistent YAML **before stopping the service**.

For a successful staging operation, activation stops the classifier, changes
the `current` symlink, starts the new version, and waits for the service to
report the configured camera/UART readiness marker for its new systemd
MainPID. If activation fails, the existing updater restores the previous
release. Interrupted activations are handled by its existing recovery
journal and boot recovery service.

To manually roll back after safely idling the machine:

```bash
ssh -t pi@192.168.1.50 'sudo classifier-update rollback --ack-idle'
```

No files under `/etc/small-item-classifier/` or
`/var/lib/small-item-classifier/profiles/` are overwritten. Neither workflow
automatically migrates profile schemas, installs OS dependencies, alters
kernel/boot settings, nor flashes MCU firmware. A newly required Python or
native library missing on the Pi causes **staging to fail without stopping
the classifier**. First install OS-level dependencies via a separate,
supervised offline package-management procedure.

The Pi must retain a safe MCU-side stop/reject policy when READY/heartbeats
disappear. Actual motor safety, camera bring-up and rollback require
hardware validation; host-only tests cannot establish those properties.

## Compare the two update paths

| Operation | Internet-connected Pi | Offline Pi |
| --- | --- | --- |
| Command location | Pi | Build host |
| Command | `sudo classifier-update apply --ack-idle` | `python3 scripts/deploy-pi-ssh.py USER@PI --ack-idle` |
| GitHub connection | Pi | Build host |
| Python packaging | Build/installation on Pi | Wheel built on host, installed on Pi |
| SSH needed | No | Yes, to Pi |
| Service/health rollback | Existing updater | Same updater logic |
| System/image update | No | No |

For the online Git/gh configuration, recovery commands and the existing
scheduled **check-only** timer, see [Pi in-place updates](pi-in-place-updates.md).
