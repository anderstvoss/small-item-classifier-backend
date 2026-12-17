#!/usr/bin/env bash
# Runs as root inside the target image, never on the build host.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
stage=/opt/classifier-app/remote-access
auth=$(cat "$stage/auth")
user=$(cat "$stage/user")
desktop=$(cat "$stage/desktop")
mode=$(cat "$stage/mode")
hostname=$(cat "$stage/hostname")
iface=$(cat "$stage/interface")
remote_sudo=$(cat "$stage/sudo")
credential=$(cat "$stage/credential")
rdp_credential=$(cat "$stage/rdp-credential")
vnc=0
rdp=0
case "$desktop" in
  both) vnc=1; rdp=1 ;;
  vnc) vnc=1 ;;
  rdp) rdp=1 ;;
  off) ;;
  *) exit 1 ;;
esac
source "$stage/account.sh"
ensure_remote_account "$user"
packages=(openssh-server avahi-daemon libnss-mdns nftables xauth systemd-networkd)
# Debian packages the networkd daemon in systemd on some releases.
if [[ -x /usr/lib/systemd/systemd-networkd ]]; then
  packages=(openssh-server avahi-daemon libnss-mdns nftables xauth)
fi
if (( vnc )); then
  packages+=(tigervnc-standalone-server openbox xterm x11-utils dbus-x11 python3-tk python3-pil.imagetk)
fi
if (( rdp )); then packages+=(xrdp xorgxrdp xserver-xorg-core dbus-x11 ssl-cert); fi
if [[ "$remote_sudo" == 1 ]]; then packages+=(sudo); fi
apt-get install -y --no-install-recommends "${packages[@]}"

case "$auth" in
  key)
    install -d -m 0700 -o "$user" -g "$user" "/home/$user/.ssh"
    install -m 0600 -o "$user" -g "$user" "$stage/credential" "/home/$user/.ssh/authorized_keys"
    ;;
  password) usermod -p "$credential" "$user" ;;
  none)
    [[ "$mode" == direct ]]
    passwd -d "$user"
    # Debian's stock SSH PAM stack includes common-auth with pam_unix nullok.
    # Refuse to build rather than silently opening or rewriting a custom PAM stack.
    grep -Eq '^[[:space:]]*@include[[:space:]]+common-auth([[:space:]]|$)' /etc/pam.d/sshd
    grep -Eq '^[[:space:]]*auth[[:space:]].*pam_unix\.so.*[[:space:]]nullok([[:space:]]|$)' /etc/pam.d/common-auth
    ;;
  *) exit 1 ;;
esac
unset credential
if [[ "$remote_sudo" == 1 ]]; then
  install -d -m 0755 /etc/sudoers.d
  printf '%s ALL=(ALL:ALL) NOPASSWD: ALL\n' "$user" > /etc/sudoers.d/90-sic-remote
  chmod 0440 /etc/sudoers.d/90-sic-remote
  visudo -cf /etc/sudoers.d/90-sic-remote
fi

# A dedicated daemon avoids inherited Include/Match ordering from the stock config.
systemctl disable ssh.service ssh.socket || true
systemctl mask ssh.service ssh.socket
install -d /etc/ssh /etc/small-item-classifier /etc/systemd/network /etc/systemd/system /usr/local/libexec
pubkey=no
password=no
empty=no
case "$auth" in
  key) pubkey=yes ;;
  password) password=yes ;;
  none) password=yes; empty=yes ;;
esac
permit_open=none
if (( vnc )); then permit_open=127.0.0.1:5901; fi
if (( rdp )); then
  if [[ "$permit_open" == none ]]; then permit_open=127.0.0.1:3389; else permit_open+=" 127.0.0.1:3389"; fi
fi
cat > /etc/ssh/sic-remote.conf <<EOF
Port 22
AddressFamily inet
ListenAddress 0.0.0.0
PermitRootLogin no
AllowUsers $user
PubkeyAuthentication $pubkey
PasswordAuthentication $password
PermitEmptyPasswords $empty
KbdInteractiveAuthentication no
UsePAM yes
AuthorizedKeysFile .ssh/authorized_keys
AllowTcpForwarding local
PermitOpen $permit_open
AllowAgentForwarding no
AllowStreamLocalForwarding no
GatewayPorts no
X11Forwarding yes
X11UseLocalhost yes
Subsystem sftp internal-sftp
EOF
install -d -m 0755 /run/sshd
ssh-keygen -A
/usr/sbin/sshd -t -f /etc/ssh/sic-remote.conf
# Never clone a host private key into multiple flashed cards.
rm -f /etc/ssh/ssh_host_*_key /etc/ssh/ssh_host_*_key.pub

# Use networkd for this Ethernet device; NetworkManager must not also manage it.
# networkd uses the first matching file: precede upstream 01-eth0.network.
install -d /etc/NetworkManager/conf.d
cat > /etc/NetworkManager/conf.d/90-sic-remote.conf <<EOF
[keyfile]
unmanaged-devices=interface-name:$iface
EOF
cat > /etc/systemd/network/00-sic-remote.network <<EOF
[Match]
Name=$iface

[Link]
RequiredForOnline=no

[Network]
IPv6AcceptRA=no
LinkLocalAddressing=ipv4
EOF
if [[ "$mode" == direct ]]; then
  printf 'DHCP=no\nAddress=10.77.0.2/30\nConfigureWithoutCarrier=yes\nIgnoreCarrierLoss=yes\n' >> /etc/systemd/network/00-sic-remote.network
else
  printf 'DHCP=ipv4\n' >> /etc/systemd/network/00-sic-remote.network
fi
printf '%s\n' "$hostname" > /etc/hostname
# Preserve other entries; add a canonical hostname mapping.
sed -i '/^127\.0\.1\.1[[:space:]]/d' /etc/hosts
printf '127.0.1.1\t%s\n' "$hostname" >> /etc/hosts
install -d /etc/avahi/services
cat > /etc/avahi/avahi-daemon.conf <<EOF
[server]
host-name=$hostname
use-ipv4=yes
use-ipv6=no
allow-interfaces=$iface
[publish]
publish-workstation=yes
EOF
cat > /etc/avahi/services/sic-ssh.service <<'EOF'
<?xml version="1.0" standalone="no"?>
<!DOCTYPE service-group SYSTEM "avahi-service.dtd">
<service-group>
  <name replace-wildcards="yes">%h SSH</name>
  <service><type>_ssh._tcp</type><port>22</port></service>
</service-group>
EOF

# The reference Pi 4 exposes bcmgenet as eth0. Configure the selected
# interface even before carrier in direct mode; no online wait is required.
# A single network manager owns this interface; other devices stay untouched.
# An inet base chain drops SSH/RDP on other network interfaces.
ports=22
if (( rdp )); then ports='{ 22, 3389 }'; fi
# It also restricts direct mode to the two configured IPv4 subnets.
# The nftables destroy command is idempotent on Debian Trixie's nftables.
install -d /etc/nftables.d
{
  echo 'destroy table inet sic_remote'
  echo 'table inet sic_remote {'
  echo ' chain input { type filter hook input priority -10; policy accept;'
  if (( rdp )); then
    echo '  iifname "lo" tcp dport 3389 accept'
    echo '  iifname != "lo" tcp dport 3350 drop'
  fi
  if [[ "$mode" == direct ]]; then
    printf '  iifname "%s" ip saddr { 169.254.0.0/16, 10.77.0.0/30 } ip daddr { 169.254.0.0/16, 10.77.0.0/30 } tcp dport %s accept\n' "$iface" "$ports"
  else
    printf '  iifname "%s" ip saddr 0.0.0.0/0 tcp dport %s accept\n' "$iface" "$ports"
  fi
  printf '  tcp dport %s drop\n' "$ports"
  echo ' }'
  echo '}'
} > /etc/nftables.d/sic-remote.nft
# Preserve the dedicated table on ordinary nftables.service reloads.
if [[ -f /etc/nftables.conf ]] && ! grep -Fq '/etc/nftables.d/sic-remote.nft' /etc/nftables.conf; then
  printf '\ninclude "/etc/nftables.d/sic-remote.nft"\n' >> /etc/nftables.conf
fi
cat > /etc/systemd/system/sic-remote-firewall.service <<'EOF'
[Unit]
Description=Small Item Classifier remote access firewall
After=nftables.service
Before=sic-remote-ssh.service xrdp.service

[Service]
Type=oneshot
ExecStart=/usr/sbin/nft -f /etc/nftables.d/sic-remote.nft
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF
cat > /etc/systemd/system/sic-remote-ssh.service <<'EOF'
[Unit]
Description=Small Item Classifier Ethernet-only SSH
Requires=sic-remote-firewall.service
After=sic-remote-firewall.service network.target

[Service]
Type=simple
RuntimeDirectory=sshd
RuntimeDirectoryMode=0755
ExecStartPre=/usr/bin/ssh-keygen -A
ExecStartPre=/usr/sbin/sshd -t -f /etc/ssh/sic-remote.conf
ExecStart=/usr/sbin/sshd -D -e -f /etc/ssh/sic-remote.conf
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

if (( vnc || rdp )); then
  # Only read access to service-owned frames; no video, SPI or UART groups.
  usermod -a -G classifier "$user"
  install -m 0755 "$stage/preview.py" /usr/local/libexec/sic-remote-preview
  install -d /etc/systemd/system/small-item-classifier.service.d
  cat > /etc/systemd/system/small-item-classifier.service.d/90-remote-preview.conf <<'EOF'
[Service]
Environment=SIC_PREVIEW_FILE=/run/small-item-classifier/remote-preview.jpg
EOF
fi
if (( vnc )); then
  install -m 0755 "$stage/desktop.sh" /usr/local/libexec/sic-remote-desktop
  cat > /etc/systemd/system/sic-remote-desktop.service <<EOF
[Unit]
Description=Small Item Classifier virtual Openbox desktop
After=sic-remote-ssh.service
Requires=sic-remote-ssh.service

[Service]
Type=simple
User=$user
Group=$user
RuntimeDirectory=sic-remote-desktop
RuntimeDirectoryMode=0700
Environment=DISPLAY=:1
Environment=XAUTHORITY=/run/sic-remote-desktop/Xauthority
Environment=XDG_RUNTIME_DIR=/run/sic-remote-desktop
WorkingDirectory=/home/$user
ExecStart=/usr/local/libexec/sic-remote-desktop
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
  systemctl enable sic-remote-desktop.service
fi
if (( rdp )); then
  rdp_user="$user"
  if [[ "$auth" != password ]]; then
    # Keep SSH's key-only/empty-password semantics intact. RDP always uses
    # a separately password-authenticated account in these modes.
    rdp_user=sic-rdp
    if getent passwd "$rdp_user" >/dev/null; then
      echo "Reserved RDP account already exists" >&2; exit 1
    fi
    useradd --create-home --user-group --shell /bin/bash -p '*' "$rdp_user"
    if [[ -n "$rdp_credential" ]]; then usermod -p "$rdp_credential" "$rdp_user"; fi
  fi
  unset rdp_credential
  groupadd -f sic-rdp-login
  usermod -a -G sic-rdp-login,classifier "$rdp_user"
  printf '#!/bin/sh\nexec openbox-session\n' > "/home/$rdp_user/.xsession"
  chown "$rdp_user:$rdp_user" "/home/$rdp_user/.xsession"
  chmod 0700 "/home/$rdp_user/.xsession"
  # Only the selected non-root account may authenticate to xrdp-sesman.
  sed -i -E 's/^[[:space:]]*AllowRootLogin=.*/AllowRootLogin=false/; s/^[[:space:]]*TerminalServerUsers=.*/TerminalServerUsers=sic-rdp-login/; s/^[[:space:]]*AlwaysGroupCheck=.*/AlwaysGroupCheck=true/' /etc/xrdp/sesman.ini
  for setting in AllowRootLogin=false TerminalServerUsers=sic-rdp-login AlwaysGroupCheck=true; do
    grep -qx "$setting" /etc/xrdp/sesman.ini || { echo "Missing xrdp policy: $setting" >&2; exit 1; }
  done
  # Ensure standard Debian TLS key access and never expose an RDP listener
  # unless the same Ethernet-only firewall as SSH was loaded successfully.
  usermod -a -G ssl-cert xrdp
  install -d /etc/systemd/system/xrdp.service.d
  cat > /etc/systemd/system/xrdp.service.d/90-sic-firewall.conf <<'EOF'
[Unit]
Requires=sic-remote-firewall.service
After=sic-remote-firewall.service

[Service]
ExecStartPre=+/usr/sbin/make-ssl-cert generate-default-snakeoil
EOF
  # Avoid cloning the Debian snakeoil TLS private key to every SD card.
  rm -f /etc/ssl/private/ssl-cert-snakeoil.key /etc/ssl/certs/ssl-cert-snakeoil.pem
  systemctl enable xrdp.service
  printf 'rdp_user=%s\n' "$rdp_user" > /etc/small-item-classifier/rdp-enabled
fi
unset rdp_credential
systemctl enable systemd-networkd.service avahi-daemon.service sic-remote-firewall.service sic-remote-ssh.service
# Non-secret state marker for offline verification.
printf 'auth=%s\nuser=%s\ndesktop=%s\nmode=%s\ninterface=%s\nsudo=%s\n' \
  "$auth" "$user" "$desktop" "$mode" "$iface" "$remote_sudo" > /etc/small-item-classifier/remote-access-enabled
