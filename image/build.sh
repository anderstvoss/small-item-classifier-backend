#!/usr/bin/env bash
# Image assembly shared by native arm64 and amd64/QEMU local builds.
# Invoke from image/build-local.sh after host dependencies are installed.
set -euo pipefail
# Image creation must not inherit a private caller umask. APT's _apt user,
# system services and the classifier account need readable/traversable files.
# This affects only this subprocess, not the caller's private log/config.
umask 022
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
src_root="$repo_root/image"
builder="${RPI_IMAGE_GEN:-$src_root/rpi-image-gen}"
config="$src_root/config/classifier.yaml"
if (( $# )) && [[ "$1" != --* ]]; then config="$1"; shift; fi
stage="$src_root/rootfs-overlay/opt/classifier-app"
displaylink=0
graphics=1
remote_args=()
while (( $# )); do
  case "$1" in
    --displaylink) displaylink=1; shift ;;
    --headless) graphics=0; shift ;;
    --enable-remote-access|--remote-sudo) remote_args+=("$1"); shift ;;
    --ssh-auth|--ssh-public-key|--ssh-user|--ssh-password-file|--rdp-password-file|--remote-desktop|--ethernet-mode|--hostname|--ethernet-interface)
      (( $# >= 2 )) || { echo "Missing value for $1" >&2; exit 2; }
      remote_args+=("$1" "$2"); shift 2 ;;
    *) echo "Unknown build flag: $1" >&2; exit 2 ;;
  esac
done

case "$(uname -m)" in
  aarch64|arm64|x86_64|amd64) ;; # QEMU/binfmt, not a CLI flag, handles cross-architecture builds
  *) echo "Unsupported host architecture: $(uname -m). Use arm64 or amd64 Linux." >&2; exit 2 ;;
esac

if [[ ! -x "$builder/rpi-image-gen" ]]; then
  echo "Missing rpi-image-gen at $builder; run bash image/build-local.sh --setup." >&2
  exit 2
fi

# Do not accidentally build relative to an arbitrary caller directory.
cd "$repo_root"
python3 tools/render_hardware.py --repo-root "$repo_root"
install -d -m 0755 "$src_root/rootfs-overlay/opt" "$stage"
rm -rf "$stage/src" "$stage/configs"
cp -R src configs "$stage/"
cp pyproject.toml "$stage/"
rm -f "$stage/.legacy-gui"
# Clear the previous build's opt-in marker even if that build was interrupted.
rm -f "$stage/install-displaylink.sh"
rm -rf -- "$stage/remote-access" "$stage/display-manager"
trap 'rm -f "$stage/install-displaylink.sh"; rm -rf -- "$stage/remote-access" "$stage/display-manager"' EXIT
if (( graphics )); then cp -R "$src_root/display-manager" "$stage/"; fi
if (( displaylink )); then
  install -m 0755 "$src_root/install-displaylink.sh" "$stage/install-displaylink.sh"
fi
if (( ${#remote_args[@]} )); then
  python3 "$src_root/remote-access.py" "$stage/remote-access" "${remote_args[@]}"
fi
# Standalone root-owned updater is kept outside the version-switched app.
updater="$src_root/rootfs-overlay/usr/local/sbin/classifier-update"
install -d -m 0755 "$src_root/rootfs-overlay/usr" "$src_root/rootfs-overlay/usr/local" "$(dirname "$updater")"
install -m 0755 scripts/classifier_update.py "$updater"
# -f means filesystem-only, not foreign architecture. Run the complete build.
if [[ -e "$builder/.git" ]]; then
  printf 'rpi-image-gen revision: %s\n' "$(git -C "$builder" rev-parse HEAD)"
fi
printf 'Image build umask: %s\n' "$(umask)"
# Upstream prints modular-crypt password hashes in configuration dumps and
# failed command lines. Redact them before they reach a terminal/tee log.
# Keep logs and intermediate config files private regardless; this is not
# a blanket guarantee against all possible secrets in upstream output.
"$builder/rpi-image-gen" build -S "$src_root" -c "$config" 2>&1 |
  sed -u -E 's/\$(1|2[abxy]?|5|6|y|gy)\$[.\/A-Za-z0-9$=,+-]+/[REDACTED_PASSWORD_HASH]/g'
echo "Image generation complete. Validate software configuration and boot on physical hardware before deployment."
