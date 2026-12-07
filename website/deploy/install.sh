#!/usr/bin/env bash
# Called through sudo over SSH with a unique, user-owned staging directory.
set -euo pipefail

stage="$(readlink -f -- "${1:?staging directory required}")"
if [[ ! "$stage" =~ ^/tmp/agentrocko-site\.[A-Za-z0-9]{8}$ ]] || [ ! -d "$stage" ]; then
  echo "Unexpected staging path" >&2
  exit 1
fi

main=/etc/caddy/Caddyfile
fragment=/etc/caddy/sites/agentrocko.caddy
site=/var/www/agentrocko
releases=/var/www/agentrocko-releases
keep_releases=5
import_line='import /etc/caddy/sites/agentrocko.caddy'
shared_import_line='import /etc/caddy/sites/*.caddy'

backup=''
release=''
previous_target=''
legacy_moved=0
config_changed=0
swapped=0
reload_attempted=0
finished=0

# Point the live site path at a directory with one atomic rename.
point_site_at() {
  local next="$site.next.$$"
  rm -f -- "$next"
  ln -s -- "$1" "$next"
  mv -Tf -- "$next" "$site"
}

rollback() {
  cp --preserve=all -- "$backup/Caddyfile" "$main"
  if test -f "$backup/agentrocko.caddy"; then
    cp --preserve=all -- "$backup/agentrocko.caddy" "$fragment"
  else
    # The fragment did not exist before this deploy; do not leave it imported.
    rm -f -- "$fragment"
  fi
  if [ "$legacy_moved" -eq 1 ]; then
    if [ -L "$site" ]; then rm -f -- "$site"; fi
    if [ ! -e "$site" ]; then mv -T -- "$previous_target" "$site"; fi
  elif [ "$swapped" -eq 1 ]; then
    if [ -n "$previous_target" ]; then
      point_site_at "$previous_target"
    else
      rm -f -- "$site"
    fi
  fi
  echo 'Restored the previous site and Caddy configuration.' >&2
}

# The staging directory holds the bcrypt preview hash; never leave it behind.
on_exit() {
  local status=$?
  trap - EXIT
  set +e
  if [ "$finished" -ne 1 ]; then
    if [ "$config_changed" -eq 1 ]; then
      rollback
      if [ "$reload_attempted" -eq 1 ]; then systemctl reload caddy; fi
    fi
    # A release that is not live after rollback is unreferenced; remove it.
    if [ -n "$release" ] && [ "$(readlink -f -- "$site")" != "$release" ]; then
      rm -rf -- "$release"
    fi
  fi
  rm -rf -- "$stage"
  exit "$status"
}
trap on_exit EXIT

for file in site/index.html site/style.css site/site.js agentrocko.caddy; do
  test -f "$stage/$file"
done
python3 - "$stage/site" <<'PY'
import pathlib, sys
root = pathlib.Path(sys.argv[1])
allowed = {'.html', '.css', '.js', '.svg', '.png', '.jpg', '.jpeg', '.webp', '.woff2'}
licenses = {'assets/fonts/BARLOW-OFL.txt', 'assets/fonts/PLEX-OFL.txt'}
for path in root.rglob('*'):
    relative = path.relative_to(root)
    if path.is_symlink() or any(part.startswith('.') for part in relative.parts):
        raise SystemExit('Refusing a hidden or symlinked site asset: ' + str(relative))
    if path.is_file() and path.suffix.lower() not in allowed and relative.as_posix() not in licenses:
        raise SystemExit('Refusing a non-public site asset: ' + str(relative))
PY

# Never replace a disk configuration if somebody changed the live config by API.
python3 - <<'PY'
import json, subprocess, urllib.request
with urllib.request.urlopen('http://127.0.0.1:2019/config/', timeout=5) as response:
    live = json.load(response)
disk = json.loads(subprocess.run(
    ['caddy', 'adapt', '--config', '/etc/caddy/Caddyfile', '--adapter', 'caddyfile'],
    capture_output=True, text=True, check=True).stdout)
if live != disk:
    raise SystemExit('Live Caddy configuration differs from disk; refusing to overwrite it.')
PY

backup="$(mktemp -d /var/backups/agentrocko-XXXXXXXX)"
cp --preserve=all -- "$main" "$backup/Caddyfile"
if test -f "$fragment"; then
  cp --preserve=all -- "$fragment" "$backup/agentrocko.caddy"
fi
if [ -L "$site" ]; then
  previous_target="$(readlink -f -- "$site")"
fi
printf '%s\n' "$previous_target" > "$backup/site-target"
printf 'BACKUP=%s\n' "$backup"

# Build a complete fresh release, so removed or renamed files never linger.
install -d -m 755 /etc/caddy/sites "$releases"
release="$(mktemp -d "$releases/$(date -u +%Y%m%dT%H%M%SZ).XXXXXX")"
chmod 755 -- "$release"
while IFS= read -r -d '' public_file; do
  relative="${public_file#"$stage/site/"}"
  install -d -m 755 -- "$(dirname -- "$release/$relative")"
  install -m 644 -- "$public_file" "$release/$relative"
done < <(find "$stage/site" -type f -print0)

config_changed=1
install -o root -g caddy -m 640 "$stage/agentrocko.caddy" "$fragment"

# Preserve every existing byte of the main file, adding only one exact import.
if ! grep -Fxq "$import_line" "$main" && ! grep -Fxq "$shared_import_line" "$main"; then
  printf '\n# Agent Rocko private website\n%s\n' "$import_line" >> "$main"
fi

if ! caddy validate --config "$main" --adapter caddyfile; then
  exit 1
fi

# First deploy with releases: move the old real directory aside, then link.
if [ -d "$site" ] && [ ! -L "$site" ]; then
  previous_target="$releases/legacy-$(date -u +%Y%m%dT%H%M%SZ)"
  printf '%s\n' "$previous_target" > "$backup/site-target"
  mv -T -- "$site" "$previous_target"
  legacy_moved=1
fi
swapped=1
point_site_at "$release"

reload_attempted=1
systemctl reload caddy
systemctl is-active --quiet caddy
finished=1

# Best effort: keep the newest releases plus the live and previous ones.
count=0
while IFS= read -r name; do
  count=$((count + 1))
  candidate="$releases/$name"
  if [ "$count" -le "$keep_releases" ] || [ "$candidate" = "$release" ] || [ "$candidate" = "$previous_target" ]; then
    continue
  fi
  rm -rf -- "$candidate" || true
done < <(find "$releases" -mindepth 1 -maxdepth 1 -type d -name '20*Z.*' -printf '%f\n' | sort -r)

printf 'SITE_INSTALLED=https://agentrocko.com\n'
printf 'RELEASE=%s\n' "$release"
