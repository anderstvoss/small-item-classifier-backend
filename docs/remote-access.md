# Ethernet-only SSH, VNC and Remote Desktop (experimental)
 
The baseline image is unchanged unless you supply --enable-remote-access. The
existing OpenSSH package may still be present in the normal image; this feature
does not alter custom baseline SSH provisioning. With the feature enabled, the
stock SSH service/socket are masked and replaced by a dedicated daemon with an
interface/source firewall and an explicit single-user authentication policy.

## Build

Run from the repo root on the supported Linux/WSL builder:

    bash image/build-local.sh --enable-remote-access --ssh-auth key \
      --ssh-public-key ~/.ssh/id_ed25519.pub

    bash image/build-local.sh --enable-remote-access --ssh-auth password \
      --ssh-password-file /absolute/path/to/private/password.txt

    bash image/build-local.sh --enable-remote-access --ssh-auth none

The default account is classifier-debug, deliberately separate from the locked
classifier hardware-service user. Override it with --ssh-user NAME. Explicitly selecting `--ssh-user pi` reuses the standard upstream locked Pi account only (normal UID, /home/pi, bash and pi primary group); active passwords and other existing accounts are rejected. Its upstream supplementary hardware groups are retained, unlike the default dedicated debug account. The file
for password mode contains one nonempty line; it is hashed on the host with
OpenSSL before staging. Do not commit the password file or distribute the built
image: its shadow hash can be attacked offline. The public key is validated
with ssh-keygen; the corresponding private key remains on the host. Host keys
are generated on first boot rather than cloned. Build output and intermediate
rootfs directories remain private. Delete or relocate stale work/ and image/out/
when switching flags. Remote access, DisplayLink and local graphical login are independent. Use `--headless` to omit LightDM without disabling the virtual VNC session.

Defaults: --hostname classifier-pi, --ethernet-interface eth0,
--ethernet-mode direct, --remote-desktop both. Select vnc, rdp, or off to
omit either or both desktop transports. With off, camera frame publication
is omitted; X11 forwarding remains available. --remote-sudo
explicitly grants unrestricted passwordless sudo (including in none mode).
Without it the account is not an administrator. The lower-level image/build.sh
accepts the same options after the optional YAML path. image/verify.sh accepts
--enable-remote-access (and --displaylink / --headless independently), never credentials.

## Direct connection

Connect the Pi and host with Ethernet and power the Pi. Leave the host wired
adapter on automatic addressing; IPv4 link-local (169.254/16) may take a minute
on Windows. The Pi also has 10.77.0.2/30 (no default gateway), configured even before
carrier so the address survives a direct cable disconnect/reconnect. The feature
advertises classifier-pi.local and _ssh._tcp via Avahi, IPv4 only. If mDNS or
automatic addressing fails, set the host wired adapter to 10.77.0.1, mask
255.255.255.252, with no gateway/DNS and SSH to 10.77.0.2.

    ssh classifier-debug@classifier-pi.local
    # or:
    ssh classifier-debug@10.77.0.2

Windows PowerShell's OpenSSH client, macOS Terminal, and Linux OpenSSH use
the same command. A static host address is often the simplest Windows fallback.
Confirm the first-use host fingerprint locally where possible. Reflashing
creates a new host key; investigate any changed-host warning before removing
an old known_hosts entry. Multiple Pi images use the same defaults; set unique
hostnames and do not put direct-mode devices on the same Ethernet segment.

--ethernet-mode dhcp uses IPv4 DHCP with key or password, not credential-free
access. It shares the network's reachability on the selected Ethernet interface.
Networkd manages the specified Ethernet device, marked unmanaged in
NetworkManager. The profile `00-sic-remote.network` precedes the upstream `01-eth0.network` DHCP profile. Offline verification rejects earlier unmasked profiles conservatively, as well as unreviewed drop-ins on the selected profile. Confirm the actual applied profile with `networkctl status eth0` after boot. Alternative custom networking stacks (ifupdown, dhcpcd, extra
firewalls) require review or must exclude that interface. No routing, bridging
or Wi-Fi configuration is added. Removing the cable does not stop SSH or the
classifier; reconnect after the host has an address.

## Windows Remote Desktop (xrdp)

With the default both mode, run mstsc.exe (or any RDP client), enter
10.77.0.2 or classifier-pi.local, choose Xorg, and log in:

- SSH password mode: the configured SSH username and password.
- SSH key or none mode: the separate account sic-rdp. Supply
  --rdp-password-file /absolute/private/rdp-password.txt at build time
  to set its password. Without that flag the account is locked; VNC
  remains immediately available, and an authorized local administrator
  can set its password with sudo passwd sic-rdp.

RDP does not accept SSH public keys or credential-free logins. The separate
account preserves key-only or credential-free SSH behavior. The RDP listener
is restricted to the same Ethernet interface/subnets as SSH (TCP 3389);
root logins and other accounts are denied. A separate Xorg/Openbox session
does not require HDMI. A fresh self-signed TLS certificate is generated per
Pi; verify the fingerprint on first use where possible. An optional SSH
tunnel is ssh -N -L 13389:127.0.0.1:3389 classifier-debug@10.77.0.2,
then connect RDP to 127.0.0.1:13389.

All Openbox sessions have a taskbar, right-click menu, terminal, file
manager, and classifier GUI (snapshot or manual image/video). The GUI
opens the service-owned camera stream by default, never the physical device. Local and remote desktops
are independent of classifier startup.

## VNC, camera and calibration

Use any TigerVNC-compatible client on Windows/Linux/macOS. Open an SSH tunnel:

    ssh -N -L 5901:127.0.0.1:5901 classifier-debug@classifier-pi.local

Point the viewer at localhost TCP 5901 (TigerVNC syntax 127.0.0.1::5901).
The Xvnc server is a virtual Openbox session at 1600x900, independent of
HDMI and DisplayLink and not a mirror of physical Xorg. The virtual session uses :1, while the local LightDM seat uses :0. It listens only on
loopback and relies on SSH for network authentication/encryption. Other
local processes can connect to the VNC socket. An X terminal plus the integrated live sorting monitor opens in that session.

The classifier retains sole CSI/USB camera, SPI and UART ownership. The runtime
publishes an atomic, latest-frame JPEG at a configured maximum of 15 fps from its
single-owner camera loop (not a second camera capture process). The integrated
GUI caches unchanged frames, displays frame age and hides stale frames after
three seconds. End-to-end latency and UART jitter must still be measured on the
Pi. The service does not rely on the desktop, and SSH remains available when
the camera or classifier fails. See [Live sorting monitor](live-monitor.md).

For graphical classification and calibration, open the existing GUI from
the remote X terminal, using the same operational snapshots as its source:

    /opt/small-item-classifier/current/.venv/bin/small-item-desktop \
      --config /etc/small-item-classifier/config.yaml \
      --snapshot /run/small-item-classifier/remote-preview.jpg

The integrated GUI follows recent frames, waits when the service is unavailable,
and clears stale images. It shows actual sorter inference results and exposes a
profile editor. Import a profile, edit the in-memory draft, explicitly apply
it to the running classifier over the restricted local control socket, or
export it to JSON without applying it. Local inference is opt-in and adds extra
load. Live application is not persisted across service restart; class IDs and
MCU routing must remain coordinated. Do not launch a second process against
the physical CSI camera or UART while the sorter owns them. For a fixed image,
copy the snapshot and use --image instead. X11 forwarding is also possible
with ssh -X and a host X server.

## Security and recovery

The firewall is a prerequisite of the SSH unit (failure prevents it starting),
matches the configured ingress interface and direct-mode IPv4 subnets, and drops
port 22 and (when enabled) RDP port 3389 on other network ingress. The daemon uses IPv4 only, excludes root, allows
one login account, and supports only the configured authentication method.
VNC cannot be reached directly from Ethernet. Only local port forwarding to enabled loopback desktop ports 5901 and/or
3389 is permitted (none with desktop off); remote forwards and
agent forwarding are disabled. The firewall and sshd config are not a
physical point-to-point detector: any host on the matching Ethernet LAN can
log in, in none mode without any credentials. Do not connect that image to
a shared LAN, or enable passwordless sudo unless you intend full root access.
The standard nftables configuration includes the dedicated rules for normal
reloads. If a custom firewall tool flushes all tables without loading that
configuration, restore the dedicated rule before making the device reachable.
This feature assumes the stock appliance firewall environment.

For initial diagnosis via console or an authorized SSH administrator:

    systemctl status sic-remote-firewall sic-remote-ssh sic-remote-desktop
    journalctl -b -u sic-remote-ssh -u sic-remote-desktop
    networkctl status eth0
    ip -4 address show eth0
    sudo nft list table inet sic_remote
    ss -lnt

The configuration, desktop launcher and OS packages live outside the
version-switched app. Normal in-place classifier updates do not intentionally
replace them. Camera preview requires an app release containing its runtime
publisher; rolling back to an older release stops preview but leaves SSH
and the desktop working. Previously flashed images require a new build
for this OS-level feature.

## Validation status / physical acceptance

Source tests cover staging, argument validation, preview publication, and
shell syntax; offline image verification checks enabled units, masked stock
SSH, configuration validity and absence of reusable host keys. Neither
source tests nor offline checks prove boot/network operation. On a Pi 4 test:
all three authentication methods (including empty password via PAM); invalid
credentials and root rejection; Ethernet cable with no DHCP; mDNS and static
fallback on each host OS; disconnect/reconnect; Wi-Fi rejection; first boot
host keys differ between cards; VNC only through forwarded port; RDP Xorg login with valid password,
reject invalid and unrelated users, no Wi-Fi access, fresh TLS identity; HDMI absent;
camera preview and calibration image; UART response latency/heartbeat while
connected and disconnected; service failure/recovery and updater rollback.
Check a fresh default-off build and all four DisplayLink/remote access
combinations. Full rootfs build and physical verification are required before
treating this feature as ready for deployment.
