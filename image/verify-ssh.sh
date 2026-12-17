#!/usr/bin/env bash
# Invoked only in an isolated mount namespace inside the builder UID mapping.
set -euo pipefail
root="${1:?rootfs required}"
if compgen -G "$root/etc/ssh/ssh_host_*_key" >/dev/null ||
   compgen -G "$root/etc/ssh/ssh_host_*_key.pub" >/dev/null; then
  echo "Refusing to modify pre-existing SSH host keys" >&2
  exit 1
fi
if [[ ! -c "$root/dev/null" ]]; then
  mkdir -p "$root/dev"
  mount --rbind /dev "$root/dev"
fi
test -c "$root/dev/null"
# Cleanup on success, partial key generation or failed sshd validation.
cleanup() {
  rm -f -- "$root"/etc/ssh/ssh_host_*_key "$root"/etc/ssh/ssh_host_*_key.pub
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
chroot "$root" /usr/bin/ssh-keygen -A
chroot "$root" /bin/bash -c 'mkdir -p /run/sshd; /usr/sbin/sshd -t -f /etc/ssh/sic-remote.conf'
