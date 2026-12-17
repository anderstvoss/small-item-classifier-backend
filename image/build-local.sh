#!/usr/bin/env bash
# Explicit, local-only Raspberry Pi image builder. No GitHub Actions storage.
set -euo pipefail
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"
# Debian may omit administrative read-only inspection commands from user PATH.
export PATH="$PATH:/usr/sbin:/sbin"
builder="${RPI_IMAGE_GEN:-$repo_root/image/rpi-image-gen}"
config="$repo_root/image/config/classifier.yaml"
mode=build
verify=1
displaylink=0
headless=0
remote_args=()
remote_enabled=0
reference_image=

usage() {
  cat <<'EOF'
Usage: bash image/build-local.sh [--setup | --check | --export-only] [--config PATH] [--no-verify] [--displaylink] [--headless] [--enable-remote-access OPTIONS]
  --setup        Install host dependencies and clone rpi-image-gen (one time)
  --check        Check prerequisites without building or installing anything
  --export-only  Verify and export an existing work/ build (repeat feature flags, not credentials)
  --config PATH  Use an alternative local image YAML (never commit passwords/keys)
  --displaylink  Include experimental ARM64 DisplayLink USB graphics (default off)
  --headless     Disable automatic local graphical login/display management
  --enable-remote-access    Opt-in direct Ethernet SSH and virtual desktop
    --ssh-auth key|password|none    Default: key
    --ssh-public-key PATH          Required for key mode
    --ssh-password-file PATH       Required for password mode
    --ssh-user NAME                Default: classifier-debug (not the service user)
    --remote-desktop both|vnc|rdp|off   Default: both
    --rdp-password-file PATH       Optional separate RDP password in key/none mode
    --ethernet-mode direct|dhcp    Default: direct; none requires direct
    --hostname NAME               Default: classifier-pi
    --ethernet-interface NAME     Default: eth0
    --remote-sudo                 Optional passwordless full sudo (dangerous)
  --reference-image PATH  Compare the exported raw image with a known-booting raw Pi OS image
  --no-verify    Skip offline rootfs and final boot-partition checks (not recommended)
  -h, --help     Print this help

Linux ARM64: native Debian/Raspberry Pi OS build.
Linux amd64: cross-architecture build with QEMU/binfmt_misc and rpi-image-gen.
Windows: use Ubuntu under WSL2 and invoke this script in the Linux filesystem.
Artifacts: image/out/ contains the raw .img, compressed image and SHA256SUMS; GitHub is not used.
EOF
}

while (( $# > 0 )); do
  case "$1" in
    --setup|--check|--export-only) mode="${1#--}"; shift ;;
    --config) [[ $# -ge 2 ]] || { usage >&2; exit 2; }; config="$2"; shift 2 ;;
    --reference-image) [[ $# -ge 2 ]] || { usage >&2; exit 2; }; reference_image="$2"; shift 2 ;;
    --displaylink) displaylink=1; shift ;;
    --headless) headless=1; shift ;;
    --enable-remote-access) remote_enabled=1; remote_args+=("$1"); shift ;;
    --remote-sudo) remote_args+=("$1"); shift ;;
    --ssh-auth|--ssh-public-key|--ssh-user|--ssh-password-file|--rdp-password-file|--remote-desktop|--ethernet-mode|--hostname|--ethernet-interface)
      (( $# >= 2 )) || { usage >&2; exit 2; }
      remote_args+=("$1" "$2"); shift 2 ;;
    --no-verify) verify=0; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unrecognized argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

if [[ -n "$reference_image" ]]; then
  [[ "$mode" == build || "$mode" == export-only ]] && (( verify )) && [[ -f "$reference_image" ]] || {
    echo "Reference image requires a raw .img, build/export mode and verification" >&2; exit 2;
  }
fi
if (( ${#remote_args[@]} && ! remote_enabled )); then
  echo "Remote options require --enable-remote-access" >&2; exit 2
fi
if [[ "$mode" != build ]] && (( ${#remote_args[@]} )); then
  if [[ "$mode" != export-only || "${remote_args[*]}" != --enable-remote-access ]]; then
    echo "Remote provisioning options apply only to image builds; export uses only --enable-remote-access" >&2; exit 2
  fi
fi

[[ "$(uname -s)" == Linux ]] || { echo "Use Linux or WSL2 (not Git Bash/MSYS)." >&2; exit 2; }
if ! command -v dpkg >/dev/null; then
  echo "A Debian/Ubuntu/Raspberry Pi OS host is required (dpkg not found)." >&2; exit 2
fi
arch="$(dpkg --print-architecture)"
case "$arch" in
  arm64|amd64) ;;
  *) echo "Unsupported host: $arch (expected arm64 or amd64)." >&2; exit 2 ;;
esac

if [[ "$mode" == setup ]]; then
  command -v sudo >/dev/null || { echo "sudo is required for host dependency installation." >&2; exit 2; }
  sudo apt-get update
  sudo apt-get install -y git python3 ca-certificates debian-archive-keyring openssl openssh-client zstd xz-utils gzip fdisk mtools
  if [[ "$arch" == amd64 ]]; then
    sudo apt-get install -y qemu-user-static binfmt-support
    sudo update-binfmts --enable qemu-aarch64
  fi
  if [[ ! -x "$builder/rpi-image-gen" ]]; then
    if [[ -e "$builder" ]]; then
      echo "$builder exists but is not an executable rpi-image-gen checkout." >&2; exit 2
    fi
    git clone --depth 1 https://github.com/raspberrypi/rpi-image-gen.git "$builder"
  fi
  ( cd "$builder" && sudo ./install_deps.sh )
  echo "Setup complete. Run: bash image/build-local.sh --check"
  exit 0
fi

for tool in git python3 find sha256sum sudo podman; do
  command -v "$tool" >/dev/null || { echo "Missing $tool; run bash image/build-local.sh --setup" >&2; exit 2; }
done
if [[ "$mode" != export-only ]]; then
  [[ -x "$builder/rpi-image-gen" ]] || {
    echo "Missing rpi-image-gen at $builder; run bash image/build-local.sh --setup" >&2; exit 2
  }
fi
if [[ "$arch" == amd64 ]]; then
  if [[ ! -r /proc/sys/fs/binfmt_misc/qemu-aarch64 ]] ||
     ! grep -q '^enabled' /proc/sys/fs/binfmt_misc/qemu-aarch64; then
    echo "ARM64 binfmt emulation is disabled. Run: sudo update-binfmts --enable qemu-aarch64" >&2
    echo "On WSL2, ensure systemd/binfmt_misc is available; see image/README.md." >&2
    exit 2
  fi
fi
if (( EUID != 0 )); then
  podman unshare true || { echo "Podman user namespace unavailable; check your host setup." >&2; exit 2; }
fi
if (( verify )); then
  for tool in sfdisk blkid mcopy mdir; do
    command -v "$tool" >/dev/null || { echo "Missing $tool; run build-local.sh --setup" >&2; exit 2; }
  done
fi
if [[ "$mode" == check ]]; then
  echo "Host ready: $arch, rpi-image-gen present, foreign binfmt (if needed) enabled."
  exit 0
fi

# rpi-image-gen output is rooted at work/ relative to the checkout.
build_flags=()
if (( displaylink )); then build_flags+=(--displaylink); fi
if (( headless )); then build_flags+=(--headless); fi
if [[ "$mode" == build ]]; then
  RPI_IMAGE_GEN="$builder" bash image/build.sh "$config" "${build_flags[@]}" "${remote_args[@]}"
fi
if (( verify )); then
  if (( remote_enabled )); then build_flags+=(--enable-remote-access); fi
  bash image/verify.sh "$repo_root/work" "${build_flags[@]}"
fi

export_flags=()
if (( verify )); then export_flags+=(--verify-boot); fi
if [[ -n "$reference_image" ]]; then export_flags+=(--reference-image "$reference_image"); fi
bash image/export-local.sh "$repo_root/work" "$repo_root/image/out" "${export_flags[@]}"
echo "Software checks do not validate camera, GPIO, UART, or first boot on actual hardware."
