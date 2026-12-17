# Install on an existing Raspberry Pi OS / Debian image

This is an alternative to building/flashing the custom image. Target: Pi 4,
64-bit Raspberry Pi OS / Debian 13 Trixie with the Raspberry Pi APT repository
already configured. Use a normal existing local account with sudo access.
No image generation, containers, or QEMU are needed.

## Install over the existing SSH connection

On the Pi, not the WSL build host:

```bash
sudo apt-get update
sudo apt-get install -y git
git clone https://github.com/anderstvoss/small-item-classifier-backend.git
cd small-item-classifier-backend
bash scripts/install-pi.sh --plan --rdp-user "$USER"
sudo bash scripts/install-pi.sh --rdp-user "$USER"
```

Omit the RDP flag to install only the software. Use the existing password for
the RDP account (the installer refuses locked/no-password accounts). The source
must be a trusted Git checkout: the script builds the committed HEAD with root
privileges, not untracked files or edits. It installs a versioned, root-owned
release at /opt/small-item-classifier/releases/<commit>, with a current symlink,
using distro Python/Picamera2/OpenCV packages and a system-site-packages venv.
It smoke-tests imports as nobody and runs a deterministic synthetic image
classification without accessing hardware. Local YAML is created only if absent
at /etc/small-item-classifier/config.yaml.

Repeat the same command with the same revision to add optional features or
resume after a partial package installation. The script will not replace an
active different release, an existing calibration, SSH configuration, Wi-Fi
credentials, hostname, physical desktop configuration or firmware. An installed
release may be updated via the existing authenticated updater if the appliance
option is installed, following its explicit idle/health-check requirements.
For GUI-only installations, switching to another commit is not automated in
this initial installer. Do not delete an active release while a program uses it.

## Windows Remote Desktop

In PowerShell: mstsc.exe. Enter the Pi's existing Wi-Fi/LAN IP or hostname,
select Xorg at the xrdp login screen, and sign in as the same local user.
xrdp uses TCP 3389 and a separate Xorg session from the local HDMI/Wayland
desktop. The installer installs Openbox and sets a per-user ~/.xsession only
if it does not already exist; it preserves custom sessions. Right-click the
Openbox desktop and open a terminal (or Xterm). Launch:

```bash
/opt/small-item-classifier/current/.venv/bin/small-item-desktop \
  --config /etc/small-item-classifier/config.yaml --configured-camera
```

The supplied machine YAML now selects USB UVC; see the [camera baseline decision](camera-baseline.md) for the persistent device path and migration. For optional CSI, set camera.backend: picamera2 or use --pi-camera. If no camera is detected, omit --configured-camera and use Open image,
Open video, or Start webcam in the GUI to test without it. Pi CSI uses the
same runtime PiCamera adapter and RGB convention and does not open UART or
drive lighting. For the Pi Camera Module 2, check
```bash
rpicam-hello --list-cameras
/opt/small-item-classifier/current/.venv/bin/small-item-diagnose \
  --probe-camera
```

A successful synthetic test is not a physical camera test. If no camera is
listed, shut down and disconnect power before checking the ribbon/connector.
Close any other camera application or stop the hardware classifier while idle
before opening CSI directly; the camera is exclusive. Save a calibration to a
user-owned file and deliberately install it as the appliance config when ready.

RDP is intended for the trusted local LAN, using the packaged xrdp login
and TLS configuration; no firewall settings are modified, no Internet port
forwarding and no passwordless login are introduced. To tunnel instead, use
a separate SSH connection with local port 13389 (then connect mstsc to
127.0.0.1:13389); this does not by itself close the Pi's LAN RDP listener:

```powershell
ssh -N -L 13389:127.0.0.1:3389 USER@PI_IP
```

Troubleshooting: systemctl status xrdp xrdp-sesman; sudo journalctl -b
-u xrdp -u xrdp-sesman; ss -lnt. If a conflicting local desktop login or
custom ~/.xsession prevents login, log out of the local session or review the
existing session file manually. Disable network-facing RDP with
sudo systemctl disable --now xrdp (do from SSH if needed).

## Optional MCU appliance mode (not required for GUI)

```bash
sudo bash scripts/install-pi.sh --rdp-user "$USER" --appliance
```

This installs the existing boot-ok, classifier and updater units and creates
the classifier system account. It does NOT enable/start the units, touch
firmware settings, or reboot. The RDP user gets read access to the classifier
group for snapshots; log out and log back in to apply group membership.
Install hardware configuration separately only after checking the
[generated wiring](generated-wiring.md), BCM pin numbers, levels and MCU
idle state. On stock Raspberry Pi OS use sudo raspi-config to disable the
serial login shell, enable serial hardware and SPI; check /dev/serial0.
For the precise Pi4 appliance UART mapping, review and apply enable_uart=1,
dtparam=spi=on, dtoverlay=disable-bt (disables Bluetooth) in
/boot/firmware/config.txt, disable hciuart if present, and remove serial
console=serial0/ttyAMA0/ttyS0 arguments from the single-line
/boot/firmware/cmdline.txt, keeping the root= and all unrelated arguments.
The optional gpio-shutdown overlay is listed in the generated wiring; do not
enable it unless the shutdown input is correctly wired. Reboot manually
when safe, verify the camera, SPI and UART device access, and check the
lighting and GPIO settings in /etc/small-item-classifier/config.yaml and
/etc/default/small-item-boot-ok before enabling any hardware services.
If the LED ring is not connected or is not needed, set lighting.enabled: false
in the YAML before starting.

**Only with the machinery idle, wiring checked and motors safely isolated:**

```bash
sudo systemctl enable small-item-updater-recover.service small-item-boot-ok.service small-item-classifier.service
sudo systemctl start small-item-updater-recover.service small-item-boot-ok.service small-item-classifier.service
systemctl status small-item-classifier.service
sudo journalctl -u small-item-classifier.service -b -n 80
```

The classifier owns the camera in appliance mode. For a remote read-only
camera input with no second camera open, launch:

```bash
/opt/small-item-classifier/current/.venv/bin/small-item-desktop \
  --config /etc/small-item-classifier/config.yaml \
  --snapshot /run/small-item-classifier/remote-preview.jpg
```

The updater-check timer is intentionally not enabled. See the existing updater
documentation before using it. The native installer does not install the
custom image's direct-Ethernet/no-password SSH server, automatic local display
switching or optional proprietary DisplayLink driver; xrdp does not need them.
Those functions continue to be available via the separate image build path.
Hardware validation (including real camera capture and RDP login) is required.
