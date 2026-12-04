#!/usr/bin/env bash
# Linux portable (phase 1): the entry of the rootless Podman container that agent-rocko.sh starts from the shared
# linux/rootfs.tar.gz. It runs as the container's root (the person's own user outside) and repeats the Windows host's
# guarded launch in the same order (native/windows_host/src/main.c: initialize_guardian_image, then the guarded setup
# and start commands): verify and record the image identity, deliver first-use qualification, verify the installation
# with setup.sh, then exec start.sh.
set -Eeuo pipefail

AR_APP_DIR="/opt/app"
AR_INSTALLED_SOURCE="/usr/local/share/agent-rocko/source"
AR_PYTHON="/usr/local/bin/python3.14"
AR_INSTALLED_BUILD_ID_FILE="/etc/agent-rocko-build-id"

ar_entry_log() {
  printf '[agent-rocko-linux] %s\n' "$*" >&2
}

# 1. cgroup v2: with --cgroupns private this shell starts in the namespace's root cgroup. A non-root cgroup that holds
# processes cannot hand controllers to its children, so move the container's processes into a leaf (ar-init) and then
# enable each delegated controller on its own: a host that does not delegate one (often cpu) still gets the others.
# Workload teardown also requires a kernel with cgroup.kill in its child cgroups.
# start.sh verifies the hierarchy it needs before starting the supervisor.
ar_cgroup_shim() {
  local root="/sys/fs/cgroup" pid controller available="" enabled=""
  local -a pids=() missing=()
  if [[ ! -r "$root/cgroup.controllers" ]] || ! mapfile -t pids < "$root/cgroup.procs"; then
    ar_entry_log "Warning: cannot read the private cgroup v2 hierarchy."
    return 0
  fi
  if (( ${#pids[@]} )); then
    if mkdir -p -- "$root/ar-init" 2>/dev/null; then
      for pid in "${pids[@]}"; do
        [[ "$pid" =~ ^[1-9][0-9]*$ ]] || continue
        printf '%s\n' "$pid" 2>/dev/null > "$root/ar-init/cgroup.procs" || true
      done
    fi
  fi
  if ! mapfile -t pids < "$root/cgroup.procs" || (( ${#pids[@]} )); then
    ar_entry_log "Warning: the root cgroup could not be emptied into ar-init; controller delegation may fail."
  else
    IFS= read -r available < "$root/cgroup.controllers" || true
    for controller in cpu memory pids; do
      if [[ " $available " == *" $controller "* ]]; then
        printf '+%s\n' "$controller" 2>/dev/null > "$root/cgroup.subtree_control" || true
      fi
    done
  fi
  IFS= read -r enabled < "$root/cgroup.subtree_control" || true
  for controller in cpu memory pids; do
    if [[ " $enabled " != *" $controller "* ]]; then
      missing+=("$controller")
    fi
  done
  if (( ${#missing[@]} )); then
    ar_entry_log "Warning: required cgroup v2 controllers unavailable in cgroup.subtree_control: ${missing[*]}."
  fi
  return 0
}
ar_cgroup_shim || true

# 2. The installed source is authoritative, exactly as the guarded Windows launch (main.c guarded_setup_command).
unset AR_SOURCE AR_IMAGE_BUILD AR_SOURCE_REFRESH AR_PYTHON_GROUPS AR_ROOTFS_COMPONENT_BUILD_REQUEST

expected="${AGENT_ROCKO_EXPECTED_BUILD_ID:-}"
if [[ ! "$expected" =~ ^build-[0-9a-f]{64}$ ]]; then
  ar_entry_log "Refusing to start without the exact build identity from agent-rocko.sh."
  exit 2
fi
if [[ ! -x "$AR_PYTHON" ]]; then
  ar_entry_log "This image has no Agent Rocko Python at $AR_PYTHON; the rootfs is incomplete."
  exit 2
fi
cd "$AR_APP_DIR"

# 3. Verify the envelope and record the image identity. This program is the one the Windows host embeds
# (native/windows_host/src/bridge/imported_image.h); a packaging test keeps the two byte-identical.
ar_imported_image_python="$(cat <<'AR_IMPORTED_IMAGE_PY'
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path

target, manifest_path = Path(sys.argv[1]), Path(sys.argv[2])
build_id = sys.argv[3]
if re.fullmatch(r"build-[0-9a-f]{64}", build_id) is None:
    raise SystemExit("Imported image requires an exact guardian build identity")
if manifest_path.is_symlink() or not manifest_path.is_file():
    raise SystemExit("Guardian envelope manifest is missing or unsafe")
if not 1 <= manifest_path.stat().st_size <= 65536:
    raise SystemExit("Guardian envelope manifest exceeds its byte bound")
manifest = json.loads(manifest_path.read_bytes())
if manifest.get("schema_version") != "1.0.0" or manifest.get("product") != "agent-rocko":
    raise SystemExit("Guardian envelope manifest belongs to another product")
rootfs = manifest.get("rootfs_sha256")
if not isinstance(rootfs, str) or "build-" + rootfs.lower() != build_id:
    raise SystemExit("Guardian identity differs from the envelope rootfs")
if not target.is_absolute() or any(p.is_symlink() for p in target.parents):
    raise SystemExit("Imported image identity path is unsafe")
if target.exists() or target.is_symlink():
    info = target.lstat()
    if not stat.S_ISREG(info.st_mode) or not 2 <= info.st_size <= 257:
        raise SystemExit("Imported image identity is unsafe")
    if target.read_bytes() != (build_id + "\n").encode("ascii"):
        raise SystemExit("Imported image already contains another build identity")
else:
    descriptor, name = tempfile.mkstemp(prefix=".agent-rocko-build-id.", dir=target.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write((build_id + "\n").encode("ascii"))
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o644)
        os.link(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    if os.name == "posix":
        directory = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
AR_IMPORTED_IMAGE_PY
)"
ar_entry_log "Verifying the image identity."
"$AR_PYTHON" -I -B -c "$ar_imported_image_python" \
  "$AR_INSTALLED_BUILD_ID_FILE" "$AR_APP_DIR/artifact-manifest.json" "$expected"

# 4. First-use qualification proof, delivered from the envelope before setup, as the Windows host does.
"$AR_PYTHON" -I -B "$AR_INSTALLED_SOURCE/packaging/linux/register_first_use_qualification.py" \
  --envelope-root "$AR_APP_DIR" --expected-build-id "$expected"

# 5. With the identity recorded and AR_SOURCE unset, setup.sh only verifies the existing installation.
ar_entry_log "Verifying the installation."
bash "$AR_INSTALLED_SOURCE/packaging/linux/setup.sh"

# 6. The normal guarded start, on the chosen loopback port.
AR_PORT="${AR_PORT:-10190}"
if [[ ! "$AR_PORT" =~ ^[0-9]{4,5}$ ]] || (( AR_PORT < 1024 || AR_PORT > 65535 )); then
  ar_entry_log "Refusing an invalid port: $AR_PORT"
  exit 2
fi
export AR_PORT
export AGENT_ROCKO_PUBLIC_INGRESS="127.0.0.1:$AR_PORT"
ar_entry_log "Starting Agent Rocko on http://127.0.0.1:$AR_PORT/"
exec bash "$AR_INSTALLED_SOURCE/packaging/linux/start.sh"
