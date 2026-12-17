#!/usr/bin/env bash
# Explicitly remove generated local image artifacts, including rootless Podman UID-mapped files.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
targets=("$repo_root/work" "$repo_root/image/out")

usage() {
  cat <<'EOF'
Usage: bash image/clean-local.sh [--dry-run]
Remove generated work/ and image/out/ for THIS checkout only.
Build scripts, the upstream image generator, local config, and credentials are retained.
The cleanup is never invoked automatically during a build.
EOF
}
case "${1:-}" in
  "") ;;
  --dry-run) dry_run=1 ;;
  -h|--help) usage; exit 0 ;;
  *) usage >&2; exit 2 ;;
esac
if (( $# > 1 )); then usage >&2; exit 2; fi
dry_run="${dry_run:-0}"

# Reject symlinks at the targets; never traverse a user-supplied linked destination.
for target in "${targets[@]}"; do
  if [[ -L "$target" ]]; then
    echo "Refusing to clean symlink: $target" >&2
    exit 2
  fi
done

# Mounted filesystems must be handled manually before deletion.
if command -v findmnt >/dev/null 2>&1; then
  while IFS= read -r mountpoint; do
    for target in "${targets[@]}"; do
      if [[ "$mountpoint" == "$target" || "$mountpoint" == "$target/"* ]]; then
        echo "Refusing to clean mounted path: $mountpoint" >&2
        exit 2
      fi
    done
  done < <(findmnt -rn -o TARGET)
fi

echo "Generated artifacts selected for deletion:"
for target in "${targets[@]}"; do
  if [[ -e "$target" ]]; then echo "  $target"; fi
done
if (( dry_run )); then
  echo "Dry run; no files removed."
  exit 0
fi

command -v podman >/dev/null || { echo "Podman required for mapped image filesystem ownership." >&2; exit 2; }
# Perform deletion as the same ordinary user who built the rootless image.
# No sudo or system-wide podman cleanup.
podman unshare rm -rf -- "${targets[@]}"
echo "Cleanup complete."
