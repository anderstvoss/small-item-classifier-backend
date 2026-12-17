#!/usr/bin/env bash
# One-time no-reflash migration of an existing /opt/classifier-app image.
# Run from a trusted, checked-out updated repository as root on the Pi.
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run with sudo on the Raspberry Pi." >&2
  exit 2
fi

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
legacy_app=/opt/classifier-app
legacy_venv=/opt/classifier-venv
base=/opt/small-item-classifier
seed="$base/releases/image-seed"
config_dir=/etc/small-item-classifier
unit_dir=/etc/systemd/system
old_classifier="$unit_dir/small-item-classifier.service"
old_boot="$unit_dir/small-item-boot-ok.service"

if [[ -L "$base/current" ]]; then
  echo "Versioned installation already present; use sudo classifier-update status."
  exit 0
fi
if [[ ! -f "$legacy_app/pyproject.toml" ||
      ! -x "$legacy_venv/bin/small-item-classifier" ||
      ! -f "$old_classifier" || ! -f "$old_boot" ]]; then
  echo "Legacy image layout not recognized; refusing to modify services." >&2
  exit 2
fi
if ! grep -q '/opt/classifier-venv/bin/small-item-classifier' "$old_classifier"; then
  echo "Unknown classifier ExecStart; review and migrate custom service manually." >&2
  exit 2
fi
if ! grep -q '/opt/classifier-venv/bin/python' "$old_boot"; then
  echo "Unknown boot service ExecStart; review and migrate manually." >&2
  exit 2
fi
test -f "$repo_root/scripts/classifier_update.py"
test -f "$repo_root/image/rootfs-overlay/etc/systemd/system/small-item-updater-recover.service"

backup="/var/backups/small-item-updater-bootstrap-$(date -u +%Y%m%dT%H%M%SZ)"
install -d -m 0700 "$backup"
cp -a "$old_classifier" "$backup/small-item-classifier.service"
cp -a "$old_boot" "$backup/small-item-boot-ok.service"

changed_services=0
created_link=0
on_error() {
  rc=$?
  trap - ERR
  if [[ "$changed_services" == 1 ]]; then
    cp -a "$backup/small-item-classifier.service" "$old_classifier"
    cp -a "$backup/small-item-boot-ok.service" "$old_boot"
    systemctl daemon-reload || true
    systemctl restart small-item-classifier.service || true
  fi
  if [[ "$created_link" == 1 && -L "$base/current" ]]; then
    rm "$base/current"
  fi
  echo "Migration failed; original unit files restored from $backup" >&2
  exit "$rc"
}
trap on_error ERR

# Stage a new virtual environment before stopping the existing classifier.
# Copy, rather than move, the old application to preserve rollback paths.
install -d -m 0755 "$base/releases" "$seed"
cp -a "$legacy_app/." "$seed/"
if [[ ! -x "$seed/.venv/bin/small-item-classifier" ]]; then
  /usr/bin/python3 -m venv --system-site-packages "$seed/.venv"
  "$seed/.venv/bin/python" -m pip install --no-deps --no-build-isolation "$seed"
fi
"$seed/.venv/bin/python" -c 'from small_item_classifier.config import load_config; load_config("/etc/small-item-classifier/config.yaml")'

# Install the independent updater and recovery unit. Keep any existing
# updater.json and all user YAML/JSON profile files unchanged.
install -d -m 0755 /usr/local/sbin "$config_dir" /var/lib/small-item-classifier
install -d -m 0755 /var/lib/small-item-classifier/profiles
chown classifier:classifier /var/lib/small-item-classifier/profiles
install -m 0755 "$repo_root/scripts/classifier_update.py" /usr/local/sbin/classifier-update
if [[ ! -e "$config_dir/updater.json" ]]; then
  install -m 0644 "$repo_root/image/rootfs-overlay/etc/small-item-classifier/updater.json" "$config_dir/updater.json"
fi
for name in small-item-updater-recover.service small-item-updater-check.service small-item-updater-check.timer; do
  install -m 0644 "$repo_root/image/rootfs-overlay/etc/systemd/system/$name" "$unit_dir/$name"
done

# Restore backups even if the editing operation stops midway.
changed_services=1
# Preserve custom service arguments, local EnvironmentFiles and drop-ins.
python3 - "$old_classifier" "$old_boot" <<'PY'
from pathlib import Path
import sys
classifier, boot = (Path(p) for p in sys.argv[1:])
text = classifier.read_text()
text = text.replace(
    "/opt/classifier-venv/bin/small-item-classifier",
    "/opt/small-item-classifier/current/.venv/bin/small-item-classifier",
)
if "SIC_READY_FILE=" not in text:
    text = text.replace(
        "[Service]\n",
        "[Service]\nEnvironment=SIC_READY_FILE=/run/small-item-classifier/classifier-ready.json\n",
        1,
    )
if "small-item-updater-recover.service" not in text:
    text = text.replace(
        "[Unit]\n", "[Unit]\nAfter=small-item-updater-recover.service\n", 1
    )
classifier.write_text(text)
boot.write_text(
    boot.read_text().replace(
        "/opt/classifier-venv/bin/python",
        "/opt/small-item-classifier/current/.venv/bin/python",
    )
)
PY
ln -s releases/image-seed "$base/current"
created_link=1
systemctl daemon-reload
systemctl enable small-item-updater-recover.service
systemctl restart small-item-classifier.service
systemctl is-active --quiet small-item-classifier.service
trap - ERR
echo "Bootstrap complete: versioned image seed installed without a reflash."
echo "Old /opt/classifier-app and /opt/classifier-venv remain for manual rollback."
echo "Verify hardware and configure GitHub auth; then run sudo classifier-update check."
