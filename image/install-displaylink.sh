#!/usr/bin/env bash
# Run only inside the target ARM64 rootfs, not on the build host.
set -euo pipefail
umask 022
export DEBIAN_FRONTEND=noninteractive
[[ "$(dpkg --print-architecture)" == arm64 ]] || { echo "DisplayLink requires the ARM64 target rootfs" >&2; exit 1; }
# Never select headers using uname -r: chroot shares the builder kernel.
shopt -s nullglob
kernels=(/lib/modules/*-rpi-v8)
(( ${#kernels[@]} > 0 )) || { echo "No Pi v8 target kernel found" >&2; exit 1; }
headers=()
for dir in "${kernels[@]}"; do headers+=("linux-headers-${dir##*/}"); done
apt-get -o APT::Update::Error-Mode=any update
apt-get install -y --no-install-recommends curl ca-certificates dkms build-essential kmod x11-xserver-utils "${headers[@]}"
keyring="$(mktemp -d)"
trap 'rm -rf -- "$keyring"' EXIT
chmod 0755 "$keyring"
curl --fail --show-error --silent --location --proto '=https' --proto-redir '=https' \
  https://www.synaptics.com/sites/default/files/Ubuntu/pool/stable/main/all/synaptics-repository-keyring.deb \
  -o "$keyring/synaptics-repository-keyring.deb"
chmod 0644 "$keyring/synaptics-repository-keyring.deb"
apt-get install -y "$keyring/synaptics-repository-keyring.deb"
# APT runs downloads/signature checks as _apt. Fail with a concrete diagnostic
# if target certificate permissions are wrong; never bypass TLS or signatures.
if ! runuser -u _apt -- test -r /etc/ssl/certs/ca-certificates.crt; then
  echo "The target _apt user cannot read the CA bundle; check build umask and rootfs permissions." >&2
  namei -l /etc/ssl/certs/ca-certificates.crt >&2 || true
  exit 1
fi
# Default apt-get update can return success with stale indexes. Fail at the
# repository error instead of continuing to a misleading missing-package error.
apt-get -o APT::Update::Error-Mode=any update
# The vendor postinst calls uname -r before our explicit DKMS invocation.
# QEMU user-mode can report the target kernel ABI instead of the host ABI.
(
  target_kernel="${kernels[0]##*/}"
  if [[ "$(uname -r)" != "$target_kernel" ]]; then
    export QEMU_UNAME="$target_kernel"
    if [[ "$(uname -r)" != "$target_kernel" ]]; then
      echo "Vendor DKMS needs the target kernel ABI; use an ARM64 QEMU build or a native host with the matching kernel." >&2
      exit 1
    fi
  fi
  echo "Target kernel: $target_kernel"
  apt-get install -y --no-install-recommends displaylink-driver
)
# Package postinst may skip DKMS in a chroot. Explicitly build the target ABI.
for dir in "${kernels[@]}"; do
  kernel="${dir##*/}"
  dkms autoinstall -k "$kernel"
  depmod "$kernel"
  modinfo -k "$kernel" evdi >/dev/null
done
# Driver lifetime is independent of the optional display manager.
systemctl add-wants multi-user.target displaylink-driver.service
# The classifier customize hook selects the boot target separately.
# Upstream assembles config.txt during late preimage hooks and enables full KMS.
# Verify the final firmware file after image generation, not in this chroot hook.
# Record package/module/service installation; final KMS is checked by verify.sh.
install -d /etc/small-item-classifier
printf 'enabled\n' > /etc/small-item-classifier/displaylink-enabled
apt-get clean
