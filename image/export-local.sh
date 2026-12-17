#!/usr/bin/env bash
# Export an existing deployment without rebuilding or changing the rootfs.
set -euo pipefail
umask 077
work="${1:?work directory required}"
out="${2:?output directory required}"
shift 2
verify_boot=0
reference=()
while (( $# )); do
  case "$1" in
    --verify-boot) verify_boot=1; shift ;;
    --reference-image) (( $# >= 2 )) || exit 2; reference=(--reference-image "$2"); shift 2 ;;
    *) echo "Unknown export option: $1" >&2; exit 2 ;;
  esac
done
if (( ${#reference[@]} && ! verify_boot )); then exit 2; fi
ns=()
if (( EUID != 0 )); then ns=(podman unshare); fi
# Check find's exit code as well as the number of results.
list="$(mktemp)"
trap 'rm -f -- "$list"' EXIT
"${ns[@]}" find "$work" -maxdepth 2 -type f \
  \( -name '*.img.zst' -o -name '*.img.xz' -o -name '*.img.gz' \) \
  -path '*/deploy-*/*' -print0 > "$list"
mapfile -d '' images < "$list"
if (( ${#images[@]} != 1 )); then
  echo "Expected one compressed image in work/deploy-*/, found ${#images[@]}." >&2
  echo "Inspect work/; no deployment files were deleted." >&2
  exit 1
fi
name="$(basename "${images[0]}")"
raw="${name%.*}"
case "$name" in
  *.zst) decoder=zstd ;;
  *.xz) decoder=xz ;;
  *.gz) decoder=gzip ;;
esac
command -v "$decoder" >/dev/null || { echo "Missing $decoder; install it or run build-local.sh --setup" >&2; exit 2; }
mkdir -p "$out"
tmp="$(mktemp -d "$out/.export.XXXXXXXX")"
trap 'rm -f -- "$list"; rm -rf -- "$tmp"' EXIT
"${ns[@]}" cat -- "${images[0]}" > "$tmp/$name"
"$decoder" -dc -- "$tmp/$name" > "$tmp/$raw"
test -s "$tmp/$raw"
if (( verify_boot )); then
  python3 "$(dirname "${BASH_SOURCE[0]}")/audit-boot.py" "$tmp/$raw" "${reference[@]}"
fi
# Refuse conflicting existing artifacts; re-exporting identical files is safe.
for file in "$name" "$raw"; do
  if [[ -e "$out/$file" || -L "$out/$file" ]]; then
    if [[ ! -f "$out/$file" || -L "$out/$file" ]] || ! cmp -s -- "$tmp/$file" "$out/$file"; then
      echo "Refusing to overwrite $out/$file; relocate prior output and retry." >&2
      exit 1
    fi
  fi
done
( cd "$tmp" && sha256sum "$name" "$raw" > SHA256SUMS && sha256sum -c SHA256SUMS )
for file in "$name" "$raw"; do
  if [[ ! -e "$out/$file" ]]; then
    # Hard-link from the same filesystem: atomic publication without overwrite.
    ln -- "$tmp/$file" "$out/$file"
  fi
done
mv -fT -- "$tmp/SHA256SUMS" "$out/SHA256SUMS"
( cd "$out" && sha256sum -c SHA256SUMS )
printf 'Flashable image: %s\nCompressed image: %s\nChecksum: %s\n' "$out/$raw" "$out/$name" "$out/SHA256SUMS"
