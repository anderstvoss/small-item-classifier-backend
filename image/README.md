# Raspberry Pi 4 appliance image — local builds

This repository contains a Raspberry Pi OS Trixie ARM64 image build recipe.
Build and verify images locally; the source-only repository does not distribute
prebuilt disk images. Offline checks do not replace physical acceptance tests.

## Supported host paths

| Build host | Procedure | Status |
| --- | --- | --- |
| Debian Bookworm/Trixie ARM64 or 64-bit Raspberry Pi OS | Native `rpi-image-gen` | Recommended/upstream-supported |
| Debian/Ubuntu x86-64 (amd64) | `qemu-user-static` + `binfmt_misc` + `rpi-image-gen` | Cross-architecture; upstream-documented, not officially supported |
| Windows 10/11 x86-64 | Ubuntu in **WSL2**, then follow amd64 Linux steps | WSL2 Linux cross-build; not native PowerShell/Git Bash |

The image is always **ARM64 for Raspberry Pi 4**. QEMU executes target
ARM64 programs during filesystem assembly; it is not merely a compiler
cross-toolchain. Upstream requires a Linux build environment with namespace and
mount support; Docker without additional mount capabilities is not a drop-in
replacement. Budget **at least 2 GB RAM and 4 GB free disk** (preferably much
more) and an internet connection for package downloads.

References:
- [rpi-image-gen Getting Started](https://github.com/raspberrypi/rpi-image-gen/blob/master/getting_started.adoc)
- [rpi-image-gen Linux ARM64 and amd64/QEMU CI](https://github.com/raspberrypi/rpi-image-gen/blob/master/.github/workflows/build.yml)
- [rpi-image-gen platform limitations](https://github.com/raspberrypi/rpi-image-gen#important)

## Linux ARM64: native build

Use Debian 12/13 ARM64, or Raspberry Pi OS 64-bit on a Pi 4 or newer.
Run from the root of this repository:

```bash
bash image/build-local.sh --setup   # one-time apt dependencies and rpi-image-gen clone
bash image/build-local.sh --check
bash image/build-local.sh           # build, verify, package and checksum image
```

The setup command installs host packages with `sudo` and clones upstream
`rpi-image-gen` into ignored `image/rpi-image-gen/`. Builds themselves use
the normal user. Offline verification uses the same `podman unshare` UID/GID mapping as image construction. Run build and verification as the same ordinary user; do not use `sudo` for either.

## Manually clean old build artifacts

A successful build leaves generated disk images in `image/out/` and rootless
Podman-managed filesystem intermediates in `work/`. These can consume substantial
disk space. Cleaning is **explicit only**; normal builds and export-only recovery
never delete previous artifacts.

From the repository root, first preview the affected directories, then remove
them when you no longer need the previous build:

```bash
bash image/clean-local.sh --dry-run
bash image/clean-local.sh
```

Run as the **same non-root account** that built the image. The utility uses
`podman unshare rm -rf` so files owned by mapped container UIDs can be removed,
and refuses symlinked target directories and mounted paths. It only targets
`work/` and `image/out/` in the current checkout, not the upstream
`image/rpi-image-gen/` checkout, credentials, source files, or other Podman data.
Copy images you want to keep outside those directories before invoking it.
Do not run it while an image build or export is active.

## Linux x86-64: cross-architecture build

Use a recent Debian or Ubuntu amd64 distribution. Run the same commands:

```bash
bash image/build-local.sh --setup
bash image/build-local.sh --check
bash image/build-local.sh
```

`--setup` additionally installs `qemu-user-static` and `binfmt-support`
and enables the `qemu-aarch64` handler. The complete build uses neither `-f` nor `-i`: upstream defines these as filesystem-only and image-only, respectively. Foreign execution is provided by QEMU/binfmt, not a builder flag.
The output is still a Raspberry Pi ARM64 image. This path is substantially
slower than native ARM64 and is outside upstream's officially supported hosts.

If the handler is disabled after a reboot:

```bash
sudo update-binfmts --enable qemu-aarch64
cat /proc/sys/fs/binfmt_misc/qemu-aarch64  # must begin with 'enabled'
```

If the handler file is missing entirely, investigate your Linux kernel's
`binfmt_misc` support before retrying; do not bypass the preflight.

## Windows 10/11: WSL2 Debian/Ubuntu cross-build

**Not a native Windows build.** Enable WSL2 from an elevated PowerShell
prompt (reboot if requested):

```powershell
wsl --install -d Ubuntu-24.04
wsl --set-default-version 2
wsl -d Ubuntu-24.04
```

In the Ubuntu shell, keep the repository **inside the WSL ext4 filesystem**
(for example under `~/src/`, not `/mnt/c/`). Clone it using your configured
GitHub authentication. Then:

```bash
cd ~/src/small-item-classifier-backend
bash image/build-local.sh --setup
bash image/build-local.sh --check
bash image/build-local.sh
```

If `binfmt_misc` cannot be enabled, first ensure WSL2 is being used
(`wsl -l -v` in PowerShell). Modern WSL supports systemd; if disabled,
enable `systemd=true` under `[boot]` in `/etc/wsl.conf` **without
overwriting other entries**, then run `wsl --shutdown` in PowerShell and
relaunch Ubuntu. Run `sudo update-binfmts --enable qemu-aarch64` and
`bash image/build-local.sh --check` again.

[Microsoft WSL installation](https://learn.microsoft.com/en-us/windows/wsl/install) ·
[Microsoft systemd / WSL](https://learn.microsoft.com/en-us/windows/wsl/systemd)

WSL2's container/namespace behavior may differ from native Linux. If its
kernel disallows required mounts, the supported fallback is a Debian ARM64
VM/host; do not assume WSL1 or Git Bash will work.

### Build permissions and logs

The image assembly subprocess sets umask 022 regardless of the invoking
shell's umask. Debian's unprivileged _apt user and the classifier account need
normal read/traverse permissions. Keep the local provisioning YAML and logs
private separately (e.g. chmod 600 on the YAML and umask 077 for the invoking
shell/tee). Never use sudo to run the wrapper for ordinary rootless builds.
The wrapper records the actual rpi-image-gen Git revision and filters modular
crypt password hashes from builder output, including error command lines.
Do not assume all other upstream secret formats are filtered; generated
intermediate configuration and images can still contain credentials.

If DisplayLink APT refresh reports sqv or TLS certificate errors, do not relax
signature checks or TLS validation. Repeat from clean work/ using the fixed
wrapper. The vendor installer requires successful index refresh and checks
that _apt can read the CA bundle. If errors persist, investigate the target
certificate/keyring permissions, clock and network separately. No global
Podman, apt-cache or WSL cleanup is required.

## Local build outputs and optional configuration

After successful build and software verification:

```text
image/out/small-item-classifier-pi4.img
image/out/small-item-classifier-pi4.img.zst
image/out/SHA256SUMS
```

Compressed output extension can change with upstream versions
(`.img.xz`, `.img.gz`, etc.). Intermediate rootfs/deploy files remain
under ignored `work/`. The packager refuses ambiguous multiple deploy images
instead of guessing, and does not automatically delete previous builds.

The exporter checks decompression, validates the actual raw image's FAT boot files
and root= partition mapping, preserves both formats and verifies their checksums.
The reference comparison is optional and does not require loop mounts or sudo. It refuses to overwrite different existing image files. Allow
space for the raw image and temporary export copies. Verify and flash the
raw image using Raspberry Pi Imager's custom-image option:

```bash
(cd image/out && sha256sum -c SHA256SUMS)
# Windows WSL: explorer.exe image/out
```

If image generation finished but verification/export failed, reuse the
existing work/ directory without rebuilding. Match the original feature flags
(no credentials or YAML required for export):

```bash
bash image/build-local.sh --export-only --displaylink --enable-remote-access
```

Add --headless only for a headless build; omit optional feature flags if
they were absent. If files from a different build exist in image/out, relocate
them first. Install the appropriate decompressor (zstd, xz-utils or gzip)
if missing. SSH verification uses a temporary private mount namespace for
/dev and removes temporary host keys even on failure. No prebuilt image is
uploaded by CI.

Custom local configuration (do not commit credentials):

```bash
bash image/build-local.sh --config /absolute/path/to/local-classifier.yaml
```

The config must include the same custom `sic-boot` image layer and Raspberry
Pi 4 ARM64 target as `image/config/classifier.yaml`. You can override
device/SSH configuration locally. Use `--no-verify` only for troubleshooting;
an image without verified rootfs/software is not ready for a physical test.

The lower-level `bash image/build.sh [config]` script remains available when
you have already provisioned rpi-image-gen; it runs both filesystem and image generation on either host architecture.

## Automatic graphical login and display management

LightDM with a GTK greeter and Openbox starts by default, independently of the
classifier. No automatic login is configured; provision the local user in your
private YAML. Native HDMI does not require the vendor driver.

```bash
bash image/build-local.sh                         # graphical login, native HDMI
bash image/build-local.sh --displaylink           # graphical login, USB graphics
bash image/build-local.sh --headless              # no DM, manual startx available
bash image/build-local.sh --displaylink --headless # USB driver only, no DM
```

Build in a fresh work directory when changing options. The matching
`--headless` and `--displaylink` arguments must also be used for standalone
offline verification. A 6 GiB or larger root partition is recommended with
DisplayLink; the graphical additions can increase image size.

The local seat uses Xorg full KMS with VC4 primary and an empty-output initial
framebuffer. Before the greeter, a bounded setup hook attempts RandR provider
binding. A low-priority timer checks for late provider registration and output
hotplug every five seconds while LightDM is running. Native HDMI/DSI/DP
connector names are preferred, other connected outputs are extended to the
right, and a USB-only monitor becomes primary. Layout is reapplied on topology
change, not continuously. This uses the first Xorg seat (:0) and LightDM's
root Xauthority; connector naming and successful USB-only initialization
must be confirmed on real hardware. If no monitor is connected, the
classifier continues independently; its services have no dependency on X.

On a graphical image, disable startup (from a console or SSH):
```bash
sudo systemctl set-default multi-user.target
sudo systemctl stop lightdm.service
```
Re-enable with `sudo systemctl set-default graphical.target` and
`sudo systemctl start lightdm.service`. To disable just automatic layout,
run `sudo systemctl disable --now sic-display-layout.timer` and remove/comment
the `display-setup-script` entry in the LightDM drop-in; log out or reboot.
A one-time console recovery is possible by appending
`systemd.unit=multi-user.target` to the single line in cmdline.txt.
A headless build omits LightDM and its scripts entirely.

For a previously built image, the application updater alone does not install
these system-level files. If you have console/SSH access and the Pi has an
internet connection, safely idle the MCU/motors, check out this revision on
the Pi, and run `sudo apt-get update` then
`sudo bash image/display-manager/install.sh`; reboot to apply. This path is
not yet hardware validated. Otherwise use a newly built image.

Design references: [LightDM config](https://github.com/ubuntu/lightdm/blob/main/data/lightdm.conf),
[Synaptics ARM/RandR notes](https://support.displaylink.com/knowledgebase/articles/1883065-using-arm-binaries-on-raspbian-on-raspberry-pi),
[Xorg config manual](https://manpages.debian.org/trixie/xserver-xorg-core/xorg.conf.5.en.html).

## Optional DisplayLink USB graphics (experimental)

The EVGA UV Plus+ 39 (100-U3-UV39-KR) is a DisplayLink USB 3.0 adapter, not
a USB-C DisplayPort Alt Mode adapter. Enable the same optional feature for it
and other compatible DisplayLink USB 3.0 adapters:

```bash
bash image/build-local.sh --displaylink
# Or for an alternate local config:
bash image/build-local.sh --config /absolute/path/to/local-classifier.yaml --displaylink
# Already configured lower-level builder:
bash image/build.sh image/config/classifier.yaml --displaylink
```

Default builds do not download/install Synaptics software or kernel headers
for DisplayLink. Build in a fresh work directory when changing the flag:
remove or move the previous ignored work/ and image/out/ after saving any
images you need. If the extra driver/development packages exhaust the default
6 GiB root partition, use a local configuration copy with root_part_size: 8G
(or larger; default is now 6 GiB). The target stays ARM64 on all host paths, including WSL2.

The opt-in build downloads the vendor's HTTPS APT repository keyring and
installs displaylink-driver with DKMS, headers for the *target* Pi v8 kernel,
and Xrandr tooling. The repository remains configured for driver updates.
The vendor EVDI package post-install hook selects its kernel using `uname -r`. On a foreign QEMU build, the installer temporarily sets `QEMU_UNAME` to the target ABI and confirms it is effective before installing the vendor package. A native build with a mismatched running kernel may fail explicitly; that path has not been validated.
The build fails if EVDI is unavailable for the target kernel; it does not
fall back to a silent first-boot download. Review the vendor's proprietary
driver license before using or distributing an enabled image. Nothing from
Synaptics is committed to this repository. The feature does not auto-login
or change the classifier/MCU services; the graphical greeter is the default
unless --headless is supplied. The adapter's
first-use firmware may be updated by the vendor driver.

After flashing and provisioning a normal local user, connect the USB adapter
to a blue USB 3 port and HDMI to the monitor, optionally use native micro-HDMI
or SSH for initial troubleshooting. On the Pi:

```bash
lsusb
uname -r
modinfo evdi
dkms status
systemctl status displaylink-driver.service
journalctl -u displaylink-driver.service -b --no-pager
```

On a graphical image the login greeter starts automatically. On a headless
image, from a local logged-in console start the existing debug desktop:

```bash
startx /usr/bin/openbox-session
```

From an X terminal, run `xrandr --listproviders` and `xrandr --query`.
If the DisplayLink provider is listed but not attached, use
`xrandr --setprovideroutputsource <DisplayLink-provider> <primary-provider>`
with the actual provider IDs/names, then `xrandr --auto`. The automatic manager attempts this before login and on hotplug. If USB-only
Xorg startup fails, use native HDMI or SSH to inspect:

```bash
systemctl status lightdm.service sic-display-layout.timer displaylink-driver.service
journalctl -b -u lightdm -u sic-display-layout.service -u displaylink-driver.service
sudo env DISPLAY=:0 XAUTHORITY=/run/lightdm/root/:0 xrandr --listproviders
sudo env DISPLAY=:0 XAUTHORITY=/run/lightdm/root/:0 /usr/local/sbin/sic-display-layout --force
```

As a last-resort diagnostic, append `video=HDMI-A-1:1280x720@60D` to the
single kernel command line and reboot; this deliberately forces a native
connector and can create an invisible/phantom display, so it is not used by
default. Remove it after testing. USB-only cold boot and hotplug are not
validated.
The adapter does not show firmware boot screens. A successful offline build
does not establish that the adapter, Xorg provider, camera, or MCU will work
on hardware. After kernel upgrades repeat `modinfo evdi` and `dkms status`.
Test live classifier latency with and without the USB monitor connected.

References: [Synaptics Linux driver and license](https://www.synaptics.com/products/displaylink-graphics/downloads/ubuntu),
[EVDI](https://github.com/DisplayLink/evdi),
[Raspberry Pi kernel headers](https://www.raspberrypi.com/documentation/computers/linux_kernel.html),
[community Pi 4/5 installation](https://github.com/jonkpirateboy/DisplayLink-on-Raspberry-Pi).
Raspberry Pi OS is a community-supported use of the Ubuntu reference driver;
the physical EVGA adapter has not been tested against this image.

### Reported WSL2 validation (2026-11-17)

A Debian Trixie amd64 WSL2 host built an ARM64 Pi 4 filesystem with the opt-in driver, then used `rpi-image-gen build -i` to generate the disk image from that existing filesystem. The build used a private 6 GiB root partition override. Kernel `6.18.60+rpt-rpi-v8`, EVDI `1.15.1`, DisplayLink `6.4.0-22`; raw image 6.26 GiB, compressed image about 720 MiB. The exact versions are observations, not pinned dependencies.

Offline verification in the original Podman namespace passed imports (including Tk/ImageTk), classifier account/profile access, updater status, synthetic red classification, firmware configuration, UART console removal and target EVDI/service checks. SHA-256 verification and Zstandard decompression passed. The final consolidated wrapper has not itself been rerun end-to-end; the constituent fixes were exercised during the staged recovery. Default-off and native builds have not been retested; no physical Pi or adapter validation yet.

If a filesystem-only run already succeeded, preserve `work/` and resume with the same checkout, configuration and work directory (do not change build identity):

```bash
image/rpi-image-gen/rpi-image-gen build -S "$PWD/image" -c /absolute/path/to/local-classifier.yaml -i
bash image/verify.sh "$PWD/work" --displaylink --headless
```

The reported old image is headless; the matching new verification flag is
`--headless`. For a default-off filesystem omit `--displaylink` from verification. Never use `sudo bash image/verify.sh` on a rootless build: host UID/GID values are shifted, and updater status creates a lock. If an earlier incorrect sudo verification created a host-root-owned `update.lock`, confirm the ownership and that no build/updater is running before removing only that intermediate lock; then rerun as the original build user. A `/proc` warning was nonfatal in the reported offline test. Do not recursively chown the rootfs. Keep build logs and provisioning configuration private even though the wrapper filters modular-crypt password hashes from upstream output.

## Optional Ethernet SSH and remote desktop (experimental)

Use the independently selectable remote-access build flag for direct Ethernet:

    bash image/build-local.sh --enable-remote-access --ssh-auth key --ssh-public-key ~/.ssh/id_ed25519.pub

Password and explicit credential-free modes, static fallback, discovery,
VNC over SSH and camera preview are documented in [remote access](../docs/remote-access.md).
The default account is classifier-debug; the production classifier account stays
non-interactive. Both virtual VNC and xrdp are installed when remote access is
selected, unless overridden. No remote-access configuration is added by default.
For a ready-to-use password-authenticated desktop over direct Ethernet, build:

    bash image/build-local.sh --enable-remote-access --ssh-auth password --ssh-password-file /absolute/private/password.txt --reference-image /absolute/known-good.img

The reference is optional; this compares the boot partitions, not the bytes or
kernel versions. Use a raw, uncompressed reference image. See [reference boot decision](../docs/reference-image-boot.md).

The remote VNC and xrdp Xorg sessions are independent of the local LightDM/Xorg seat. All three flags (`--headless`, `--displaylink`, `--enable-remote-access`) may be combined; `--headless` only disables the local greeter, not virtual VNC or xrdp.

## First-flash checks / security

- **No default password or bundled credentials.** Configure an authorized user
  and SSH public key with a private config override, or provision an account
  from a local console. Never commit SSH keys, passwords, or tokens.
- Edit `configs/hardware.json` for the actual MCU, `boot_ok_bcm`, and
  `shutdown_bcm`, then run `python3 tools/render_hardware.py`.
- Pi Camera Module 2 uses the CSI ribbon; verify with
  `rpicam-hello --list-cameras` on the flashed Pi.
- Confirm `/dev/serial0` is not owned by a Linux login console.
- Verify the WS2812B ring uses **SPI0 MOSI GPIO10 / physical pin 19**
  through a 5 V AHCT logic-level shifter. Verify `/dev/spidev0.0`,
  the `classifier` account's `spi` group access and the profile's RGB
  setting. See [ring wiring and power limits](../docs/lighting.md).
- Verify GPIO23 BOOT_OK, GPIO17 shutdown, and GPIO3 wake; check
  `WAKE_ON_GPIO=1` in Pi 4 EEPROM (not the SD image).
- 3.3 V IO only, common ground. MCU drives GPIO3 and GPIO17 via separate,
  short open-drain pulls to ground; do not hold GPIO3 low.
- Run physical camera, timing, UART, and systemd checks from
  [validation plan](../docs/validation.md).
- Graphical login is the default; use `--headless` for console-only startup.
  With a provisioned user and display, `startx /usr/bin/openbox-session` is
  available on headless images.

## Distribution policy

CI runs source tests and firmware builds; it does not publish Raspberry Pi
disk images. Build locally and do not redistribute provisioned images:
they may contain credentials, and OS packages and firmware carry their own
redistribution and corresponding-source obligations.

## Updating an already flashed appliance

The image now boots from `/opt/small-item-classifier/current`, initially
pointing to `releases/image-seed`. The standalone updater, profile/state
paths and systemd services are installed by the image build; the updater is
not tied to whichever classifier release is active. Configure authentication
and use `sudo classifier-update check` then
`sudo classifier-update apply --ack-idle` after physically verifying the
MCU and motors are safe. The `small-item-updater-check.timer` is installed
but **not enabled** by default. Never put a token
or private key in a distributed image. Details: [in-place updates](../docs/pi-in-place-updates.md).

Previously flashed images using `/opt/classifier-app` and
`/opt/classifier-venv` do **not** gain this updater without a one-time
bootstrap or a new image; the new installer cannot reach backward in time.
