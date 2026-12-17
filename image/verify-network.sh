#!/usr/bin/env bash
# Offline conservative check of networkd's lexically first matching file.
set -euo pipefail
export LC_ALL=C
root="$1"
marker="$root/etc/small-item-classifier/remote-access-enabled"
iface="$(sed -n 's/^interface=//p' "$marker")"
mode="$(sed -n 's/^mode=//p' "$marker")"
name=00-sic-remote.network
profile="$root/etc/systemd/network/$name"
test -n "$iface"
test -f "$profile"
# Check the complete known profile, including its unambiguous Name match.
expected=$(printf '[Match]\nName=%s\n\n[Link]\nRequiredForOnline=no\n\n[Network]\nIPv6AcceptRA=no\nLinkLocalAddressing=ipv4\n' "$iface")
case "$mode" in
  direct) expected+=$'\nDHCP=no\nAddress=10.77.0.2/30\nConfigureWithoutCarrier=yes\nIgnoreCarrierLoss=yes' ;;
  dhcp) expected+=$'\nDHCP=ipv4' ;;
  *) echo "Unknown Ethernet mode: $mode" >&2; exit 1 ;;
esac
if [[ "$(cat "$profile")" != "$expected" ]]; then
  echo "Unexpected networkd profile: $profile" >&2
  exit 1
fi
# Fail closed on any earlier candidate; it might match the Ethernet
# device. Check directories in precedence order, honoring same-name masks.
declare -A seen=()
shopt -s nullglob
for dir in /etc/systemd/network /run/systemd/network /usr/local/lib/systemd/network /usr/lib/systemd/network /lib/systemd/network; do
  for drop in "$root$dir/$name.d/"*.conf "$root$dir/network.d/"*.conf; do
    echo "Unreviewed networkd drop-in: $drop" >&2
    exit 1
  done
  for file in "$root$dir/"*.network; do
    base="${file##*/}"
    [[ -z "${seen[$base]+x}" ]] || continue
    seen["$base"]=1
    [[ "$base" < "$name" ]] || continue
    if [[ -L "$file" && "$(readlink "$file")" == /dev/null ]]; then continue; fi
    if [[ ! -L "$file" && ! -s "$file" ]]; then continue; fi
    echo "Earlier networkd profile could override $name: $file" >&2
    exit 1
  done
done
grep -Fxq "unmanaged-devices=interface-name:$iface" "$root/etc/NetworkManager/conf.d/90-sic-remote.conf"
echo "Networkd profile precedence: OK ($iface, $mode)"
