#!/usr/bin/env bash
# Source only inside a fresh image build. Never repurpose arbitrary accounts.
ensure_remote_account() {
  local user="$1" entry name uid gid home shell shadow hash
  if ! entry=$(getent passwd "$user"); then
    useradd --create-home --user-group --shell /bin/bash -p '*' "$user"
    return
  fi
  IFS=: read -r name _ uid gid _ home shell <<< "$entry"
  if [[ "$user" != pi || "$name" != pi || ! "$uid" =~ ^[0-9]+$ ||
        "$home" != /home/pi || "$shell" != /bin/bash ]] ||
     (( uid < 1000 || uid >= 60000 )) ||
     [[ "$(id -gn "$user")" != pi ]]; then
    echo "Remote account already exists and is not the standard image-builder pi account" >&2
    return 1
  fi
  shadow=$(getent shadow "$user") || return 1
  IFS=: read -r _ hash _ <<< "$shadow"
  # An explicitly selected pi may be reused ONLY if it has no usable password.
  if [[ "$hash" != '!'* && "$hash" != '*'* ]]; then
    echo "Existing pi account has active credentials; refusing to overwrite" >&2
    return 1
  fi
  echo "Reusing locked image-builder pi account"
}
