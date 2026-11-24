#!/usr/bin/env bash
# Called through sudo over SSH with a unique, user-owned staging directory.
set -euo pipefail

stage="$(readlink -f -- "${1:?staging directory required}")"
case "$stage" in
  /tmp/agentrocko-site.*) ;;
  *) echo "Unexpected staging path" >&2; exit 1 ;;
esac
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

main=/etc/caddy/Caddyfile
fragment=/etc/caddy/sites/agentrocko.caddy
site=/var/www/agentrocko
import_line='import /etc/caddy/sites/agentrocko.caddy'
shared_import_line='import /etc/caddy/sites/*.caddy'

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
if test -d "$site"; then
  cp -a -- "$site" "$backup/site"
fi
printf 'BACKUP=%s\n' "$backup"

install -d -m 755 /etc/caddy/sites
install -d -m 755 "$site"
while IFS= read -r -d '' public_file; do
  relative="${public_file#"$stage/site/"}"
  install -d -m 755 -- "$(dirname -- "$site/$relative")"
  install -m 644 -- "$public_file" "$site/$relative"
done < <(find "$stage/site" -type f -print0)
install -o root -g caddy -m 640 "$stage/agentrocko.caddy" "$fragment"

# Preserve every existing byte of the main file, adding only one exact import.
if ! grep -Fxq "$import_line" "$main" && ! grep -Fxq "$shared_import_line" "$main"; then
  printf '\n# Agent Rocko private website\n%s\n' "$import_line" >> "$main"
fi

rollback() {
  cp --preserve=all -- "$backup/Caddyfile" "$main"
  if test -f "$backup/agentrocko.caddy"; then
    cp --preserve=all -- "$backup/agentrocko.caddy" "$fragment"
  fi
  if test -d "$backup/site"; then
    cp -a -- "$backup/site/." "$site/"
  fi
  echo 'Restored the previous main configuration; new files remain backed up or unreferenced.' >&2
}

if ! caddy validate --config "$main" --adapter caddyfile; then
  rollback
  exit 1
fi
if ! systemctl reload caddy; then
  rollback
  systemctl reload caddy
  exit 1
fi
systemctl is-active --quiet caddy
printf 'SITE_INSTALLED=https://agentrocko.com\n'
printf 'STAGING=%s\n' "$stage"
