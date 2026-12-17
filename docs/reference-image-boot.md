# Reference image boot decision (2026-11-18)

## Evidence, not assumptions

The stock Raspberry Pi Imager image booted on the same Pi 4 Model B and
permitted SSH on Wi-Fi. Its reported OS was Debian GNU/Linux 13.7
(Trixie), aarch64, kernel 6.18.50+rpt-rpi-v8; the boot log reported
bcmgenet and eth0, with Ethernet unplugged during that Wi-Fi test.
No failed systemd units were reported. The USB UVC webcam
(05a3:9331) worked with the classifier; CSI detection is a separate
unresolved hardware issue.

The custom image previously passed rootfs/software and checksum checks:
Trixie ARM64, kernel 6.18.60+rpt-rpi-v8, approximately 6.26 GiB raw.
On a direct Windows Ethernet link, the host was 10.77.0.1/30, but
SSH to 10.77.0.2 timed out and the neighbor was unreachable. Physical
link LEDs/ACT activity do not prove a working kernel, root mount, IP
address or daemon. This distinguishes failure below TCP from a rejected
SSH login; it does not identify the cause.

The actual known-booting raw stock image was not available for a
byte-level inspection in this review. Do not claim the custom boot
failure is resolved or attribute it to the kernel version difference.

## Adopted image target

- Raspberry Pi OS/Debian Trixie ARM64, Pi 4 boot firmware, Pi 4 DTB,
  and the matching v8 kernel/modules; no blind downgrade to an old
  kernel or transplant of a stock cmdline/root PARTUUID.
- Pi 4 Ethernet interface eth0 by default (confirmed by reference
  log). Networkd exclusively manages the requested interface on the
  custom direct-access image; NetworkManager excludes only that
  interface. Static 10.77.0.2/30 is configured before cable carrier and
  retained across link loss; IPv4 link-local and mDNS remain available.
  No gateway or DNS on the direct link. SSH startup does not require
  network-online, camera detection, or a desktop.
- Local LightDM/Openbox remains default; remote builds additionally
  default to both headless VNC and xrdp/Xorg. DisplayLink stays opt-in.
- Keep the production classifier user noninteractive. Use a password
  build to get both desktop transports immediately with one account.
  Key/none SSH is supported with a separate authenticated RDP user.

## Boot validation iteration: root device mapping

A historical local build with temporary account and Ethernet fixes generated the raw image and passed offline rootfs checks, but final audit rejected `root=/dev/disk/by-slot/system`. Upstream revision `c7d34ba246c7ad2476217f1f0c54d40ceeb76a0c` intentionally defaults to a boot-relative udev alias. This rejection was not proof of a boot defect. The clear MBR appliance now explicitly selects `image.devid_scheme: partuuid` (supported by that revision). Upstream generates the final MBR signature, cmdline root=PARTUUID and both fstab mount identifiers consistently. The strict raw-image audit remains enabled. Rebuild from the validation branch with the default config; existing by-slot images are not converted by export-only. A successful audit and physical boot are still pending.

## Compare actual flashable images before flashing

Run on the build host (not the Pi). Obtain an uncompressed copy of the
exact successfully booted reference .img, preferably the original
pristine download rather than a used SD-card dump containing credentials.

    bash image/build-local.sh --setup
    bash image/build-local.sh --enable-remote-access --ssh-auth password \
      --ssh-password-file /absolute/private/password.txt \
      --reference-image /absolute/reference.img

Or inspect existing raw images without rebuilding:

    python3 image/audit-boot.py image/out/small-item-classifier-pi4.img \
      --reference-image /absolute/reference.img

The read-only audit reports partition layout and selected firmware
settings, checks FAT/ext4, required boot artifacts and the root argument
against each image's OWN partition or filesystem identifier. It is
run on the decompressed deployment before the normal wrapper publishes
verified output, not only on the intermediate rootfs. It does not
prove that kernel modules, EEPROM, the initramfs, or actual hardware
boot correctly. A different kernel version alone is not an error.

## Isolate direct Ethernet on the booting stock image

Use the working Wi-Fi SSH session, with the cable connected, and confirm
the Ethernet device and manager:

    ip -br link
    ip -br addr
    nmcli device status
    sudo ethtool eth0

If NetworkManager owns eth0, create a dedicated local-only profile
without altering the existing Wi-Fi profile:

    sudo nmcli connection add type ethernet ifname eth0 con-name sic-direct \
      ipv4.method manual ipv4.addresses 10.77.0.2/30 ipv4.never-default yes \
      ipv6.method disabled connection.autoconnect yes connection.autoconnect-priority 100
    sudo nmcli connection up sic-direct

Use an existing SSH-enabled stock login; set the Windows wired adapter to
10.77.0.1, prefix 30, no gateway/DNS. Test `ping 10.77.0.2`,
`Get-NetNeighbor -IPAddress 10.77.0.2`, and
`Test-NetConnection 10.77.0.2 -Port 22` in PowerShell. If stock Ethernet
also fails, investigate cable, link state, addressing and host route
before changing the image generator. Delete the temporary stock profile
with `sudo nmcli connection delete sic-direct` if no longer needed.

## First physical acceptance of the custom image

Flash to a separate known-good SD card; disconnect the MCU and motors
during boot/network tests. Start with native HDMI or serial-independent
console diagnostics if Ethernet is unreachable (the appliance reserves
UART for the MCU). No DisplayLink required for the first test. Confirm:

    uname -a
    ip -br link
    ip -4 addr show eth0
    networkctl status eth0
    systemctl --failed
    systemctl status systemd-networkd sic-remote-firewall sic-remote-ssh
    journalctl -b -u systemd-networkd -u sic-remote-firewall -u sic-remote-ssh
    sudo nft list table inet sic_remote
    ss -lnt

With Windows still on 10.77.0.1/30, verify ARP before testing SSH.
Check mDNS separately from the static address. Confirm remote sessions
with HDMI absent and with a cable disconnect/reconnect, then test local
Openbox, remote VNC tunnel and xrdp Xorg login. Confirm no SSH/RDP on
Wi-Fi and no camera/MCU dependency for logging in. See [remote access](remote-access.md).
Only then validate camera and MCU independently. The alternative stock
image install remains available per [native Pi install](native-pi-install.md);
it preserves the stock boot stack and is useful as a recovery path.
