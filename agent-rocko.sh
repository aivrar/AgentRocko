#!/usr/bin/env bash
# Agent Rocko for Linux (phase 1): runs the same portable folder as Windows (AgentRocko.exe beside linux/rootfs.tar.gz
# and artifact-manifest.json) in a rootless Podman container, with no second image and no Windows parts.
#   bash ./agent-rocko.sh            start, open the browser, stop on Ctrl+C
#   bash ./agent-rocko.sh --help     everything else
set -Eeuo pipefail
umask 022

ar_say() { printf 'agent-rocko: %s\n' "$*"; }
ar_fail() { printf 'agent-rocko: %s\n' "$*" >&2; exit "${ar_fail_status:-2}"; }

ar_usage() {
  cat <<'EOF'
Usage: bash ./agent-rocko.sh [start|stop|status|remove] [options]

Commands:
  start            Start Agent Rocko (the default) and open it in a browser. Ctrl+C stops it.
  stop             Stop a running Agent Rocko cleanly.
  status           Show whether it runs, its build, its runtime folder and its address.
  remove           Stop it, then delete the unpacked Linux image (linux-runtime). Your data
                   (linux-state) stays unless --purge-state is also given. Same as --remove.

Options:
  --runtime-dir DIR   Where linux-runtime/ and linux-state/ live (default: this folder). Needed when
                      this folder is on a Windows (NTFS/exFAT/FAT) or network drive, for example:
                      --runtime-dir "$HOME/.local/share/agent-rocko"
  --port N            Loopback port, 1024-65535 (default 10190).
  --no-browser        Do not open a browser; print the address instead.
  --detach            Start in the background and return; use "stop" later.
  --gpu               Pass NVIDIA GPUs through (needs the NVIDIA Container Toolkit's CDI spec).
  --purge-state       With remove: also delete linux-state (settings, chats, logs). Cannot be undone.
  -h, --help          Show this help.

Needs: 64-bit x86_64 Linux, rootless Podman (with subuid/subgid ranges for your user), cgroup v2,
flock, sha256sum, stat, tar, timeout and python3. Optional: a web browser, NVIDIA Container Toolkit.
EOF
}

# ---- arguments --------------------------------------------------------------------------------------------------
ar_command=""
ar_runtime_arg=""
ar_port=10190
ar_open_browser=1
ar_detach=0
ar_gpu=0
ar_purge_state=0
while (( $# )); do
  case "$1" in
    start|stop|status|remove)
      [[ -z "$ar_command" ]] || ar_fail "Give one command only (got $ar_command and $1)."
      ar_command="$1" ;;
    --remove)
      [[ -z "$ar_command" || "$ar_command" == "remove" ]] || ar_fail "Give one command only (got $ar_command and --remove)."
      ar_command="remove" ;;
    --runtime-dir)
      [[ $# -ge 2 && -n "$2" ]] || ar_fail "--runtime-dir needs a folder."
      ar_runtime_arg="$2"; shift ;;
    --runtime-dir=*)
      ar_runtime_arg="${1#--runtime-dir=}"
      [[ -n "$ar_runtime_arg" ]] || ar_fail "--runtime-dir needs a folder." ;;
    --port)
      (( $# >= 2 )) || ar_fail "--port needs a number."
      ar_port="$2"; shift ;;
    --port=*) ar_port="${1#--port=}" ;;
    --no-browser) ar_open_browser=0 ;;
    --detach) ar_detach=1 ;;
    --gpu) ar_gpu=1 ;;
    --purge-state) ar_purge_state=1 ;;
    -h|--help) ar_usage; exit 0 ;;
    *) ar_usage >&2; ar_fail "Unknown argument: $1" ;;
  esac
  shift
done
ar_command="${ar_command:-start}"
if [[ ! "$ar_port" =~ ^[1-9][0-9]{3,4}$ ]] || (( ar_port < 1024 || ar_port > 65535 )); then
  ar_fail "--port must be a number from 1024 to 65535."
fi
if (( ar_purge_state )) && [[ "$ar_command" != "remove" ]]; then
  ar_fail "--purge-state is only used with remove."
fi

# ---- paths and names --------------------------------------------------------------------------------------------
ar_launcher="$(readlink -f -- "${BASH_SOURCE[0]}")" || ar_fail "Cannot resolve the launcher path."
ar_app_dir="$(dirname -- "$ar_launcher")"
ar_manifest="$ar_app_dir/artifact-manifest.json"
ar_tarball="$ar_app_dir/linux/rootfs.tar.gz"
ar_entry="$ar_app_dir/packaging/linux/container_entry.sh"
ar_runtime_dir="$(realpath -m -- "${ar_runtime_arg:-$ar_app_dir}")" || ar_fail "Cannot resolve the runtime path."
[[ "$ar_runtime_dir" == /* && "$ar_runtime_dir" != "/" ]] || ar_fail "The runtime folder must be an absolute folder other than /."
[[ "$ar_app_dir" != *:* && "$ar_runtime_dir" != *:* ]] || ar_fail "Podman bind paths must not contain a colon."
ar_runtime_root="$ar_runtime_dir/linux-runtime"
ar_state_dir="$ar_runtime_dir/linux-state"
ar_lock_file="$ar_runtime_dir/.agent-rocko.lock"

command -v sha256sum >/dev/null 2>&1 || ar_fail "sha256sum is missing (install coreutils)."
ar_container="agent-rocko-$(printf '%s' "$ar_runtime_dir" | sha256sum | cut -c1-12)"

# ---- podman helpers ---------------------------------------------------------------------------------------------
ar_need_podman() {
  command -v podman >/dev/null 2>&1 ||
    ar_fail "Podman is missing. Install it (Debian/Ubuntu: sudo apt install podman; Fedora: sudo dnf install podman)."
}
ar_podman() { podman "$@" 8>&-; }

# Podman exit 1 means missing. Other failures must never authorize deletion.
ar_container_exists() {
  local status=0
  ar_podman container exists "$1" || status=$?
  case "$status" in
    0|1) return "$status" ;;
    *) ar_fail "Podman could not verify container $1 (exit $status)." ;;
  esac
}

ar_inspect() {  # $1: container reference, $2: format; empty only on confirmed absence
  local value
  if ar_container_exists "$1"; then
    if value="$(ar_podman container inspect --format "$2" "$1")"; then
      [[ -n "$value" ]] || ar_fail "Podman returned no inspection data for container $1."
      printf '%s\n' "$value"
    elif ar_container_exists "$1"; then
      ar_fail "Podman could not inspect container $1."
    fi
  fi
}

ar_container_id() {
  local id
  id="$(ar_inspect "$ar_container" '{{.Id}}')" || return 2
  [[ -z "$id" || "$id" =~ ^[0-9a-f]{64}$ ]] || ar_fail "Podman returned an invalid container ID."
  printf '%s\n' "$id"
}

ar_container_state() {  # running, stopped or absent
  local running=""
  if [[ -n "$1" ]]; then running="$(ar_inspect "$1" '{{.State.Running}}')" || return 2; fi
  case "$running" in
    true) printf 'running\n' ;;
    false) printf 'stopped\n' ;;
    '') printf 'absent\n' ;;
    *) ar_fail "Podman returned an invalid state for container $1." ;;
  esac
}

# Podman persists the launch metadata in the exact container's configuration across launcher invocations.
ar_read_container_metadata() {
  local env_lines line
  ar_live_port="" ar_live_build="" ar_live_instance=""
  env_lines="$(ar_inspect "$1" '{{range .Config.Env}}{{println .}}{{end}}')" || return 2
  while IFS= read -r line; do
    case "$line" in
      AR_PORT=*) ar_live_port="${line#*=}" ;;
      AGENT_ROCKO_EXPECTED_BUILD_ID=*) ar_live_build="${line#*=}" ;;
      AR_DISTRO_INSTANCE_ID=*) ar_live_instance="${line#*=}" ;;
    esac
  done <<< "$env_lines"
}
ar_show_logs() {
  printf 'agent-rocko: the last lines Agent Rocko wrote:\n' >&2
  ar_podman logs --tail 40 "$1" >&2 || true
}
ar_stop_container() {
  local cid="$1" state
  state="$(ar_container_state "$cid")" || return 2
  if [[ "$state" == "running" ]]; then
    ar_say "Stopping Agent Rocko..."
    # The supervisor is PID 1 and handles SIGTERM directly.
    if ! ar_podman stop --time 20 "$cid" >/dev/null && ar_container_exists "$cid"; then
      ar_fail "Podman could not stop container $cid."
    fi
    state="$(ar_container_state "$cid")" || return 2
  fi
  [[ "$state" != "running" ]] || ar_fail "Container $cid is still running."
  if [[ "$state" == "stopped" ]]; then
    if ! ar_podman rm "$cid" >/dev/null && ar_container_exists "$cid"; then
      ar_fail "Podman could not remove container $cid."
    fi
    if ar_container_exists "$cid"; then ar_fail "Container $cid still exists after removal."; fi
  fi
}

# ---- the envelope: build identity ------------------------------------------------------------------------------
ar_read_build_sha() {
  python3 -I -S - "$ar_manifest" <<'PY' || ar_fail "artifact-manifest.json is invalid or unsafe in $ar_app_dir."
import json, os, re, stat, sys

def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate keys")
    return result

def invalid_constant(value):
    raise ValueError(value)

try:
    with os.fdopen(os.open(sys.argv[1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("manifest must be a regular file")
        raw = stream.read(65537)
    if not 1 <= len(raw) <= 65536:
        raise ValueError("manifest exceeds its size bound")
    manifest = json.loads(raw, object_pairs_hook=unique_object, parse_constant=invalid_constant)
    if not isinstance(manifest, dict) or manifest.get("schema_version") != "1.0.0" or manifest.get("product") != "agent-rocko":
        raise ValueError("unexpected schema or product")
    sha = manifest.get("rootfs_sha256")
    if not isinstance(sha, str) or re.fullmatch(r"[0-9a-fA-F]{64}", sha) is None:
        raise ValueError("invalid rootfs_sha256")
except (OSError, ValueError, RecursionError) as error:
    sys.exit(str(error))
print(sha.lower())
PY
}

# ---- checks before a start --------------------------------------------------------------------------------------
ar_check_host() {
  [[ "$(uname -s)" == "Linux" ]] || ar_fail "agent-rocko.sh runs on Linux. On Windows, start AgentRocko.exe."
  [[ "$(uname -m)" == "x86_64" ]] ||
    ar_fail "Agent Rocko's Linux image is built for 64-bit x86_64; this computer is $(uname -m)."
  (( EUID != 0 )) ||
    ar_fail "Run agent-rocko.sh as your normal user, not root or sudo: it uses rootless Podman."
  local tool
  for tool in flock stat tar timeout python3; do
    command -v "$tool" >/dev/null 2>&1 || ar_fail "$tool is missing; install it to start Agent Rocko."
  done
  ar_need_podman
  if ! ar_podman unshare true >/dev/null 2>&1; then
    ar_fail "Rootless Podman cannot map users. Give your user subordinate ID ranges and refresh Podman:
  sudo usermod --add-subuids 100000-165535 --add-subgids 100000-165535 $(id -un)
  podman system migrate
(Debian/Ubuntu also need the uidmap package: sudo apt install podman uidmap)"
  fi
  [[ "$(stat -f -c '%T' /sys/fs/cgroup 2>/dev/null)" == "cgroup2fs" ]] ||
    ar_fail "Agent Rocko needs the unified cgroup v2 hierarchy (/sys/fs/cgroup). Most current distributions use it by default."
}

ar_check_runtime_filesystem() {
  local type magic
  type="$(stat -f -c '%T' -- "$ar_runtime_dir")" || ar_fail "Cannot read the file system of $ar_runtime_dir."
  magic="$(stat -f -c '%t' -- "$ar_runtime_dir" 2>/dev/null || true)"
  case "$type" in
    fuseblk|ntfs|ntfs3|exfat|vfat|msdos|fat|cifs|smb|smb2|smb3|smbfs|9p|v9fs|drvfs)
      type="refused:$type" ;;
  esac
  case "${magic,,}" in
    5346544e|7366746e|2011bab0|4d44|ff534d42|fe534d42|517b|65735546|1021997) type="refused:$type" ;;
  esac
  if [[ "$type" == refused:* ]]; then
    ar_fail "The runtime folder $ar_runtime_dir is on a ${type#refused:} file system, which cannot hold Linux file owners and permissions.
Keep the runtime on a Linux file system, for example:
  bash ./agent-rocko.sh --runtime-dir \"\$HOME/.local/share/agent-rocko\""
  fi
}

ar_port_in_use() {
  (exec 3<>"/dev/tcp/127.0.0.1/$ar_port") >/dev/null 2>&1
}

ar_gpu_arguments=()
ar_check_gpu() {
  (( ar_gpu )) || return 0
  local spec cdi=0
  for spec in /etc/cdi/nvidia.yaml /etc/cdi/nvidia.json /var/run/cdi/nvidia.yaml /var/run/cdi/nvidia.json; do
    [[ -f "$spec" ]] && cdi=1
  done
  if (( ! cdi )) && command -v nvidia-ctk >/dev/null 2>&1; then
    local listed
    listed="$(nvidia-ctk cdi list 2>/dev/null || true)"
    [[ "$listed" == *nvidia.com/gpu* ]] && cdi=1
  fi
  if (( cdi )); then
    ar_gpu_arguments=(--device nvidia.com/gpu=all)
    return 0
  fi
  if [[ -e /dev/nvidia0 ]]; then
    ar_fail "--gpu: the NVIDIA driver is present but Podman has no NVIDIA CDI spec. Install the NVIDIA Container Toolkit, then:
  sudo nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml
Or start without --gpu."
  fi
  ar_fail "--gpu: no NVIDIA GPU driver was found (/dev/nvidia0 is missing). Install the NVIDIA driver and the NVIDIA Container Toolkit, or start without --gpu."
}

# ---- the unpacked image -----------------------------------------------------------------------------------------
ar_staging=""
ar_cleanup_staging() {
  if [[ -n "$ar_staging" && -e "$ar_staging" ]]; then
    ar_podman unshare rm -rf -- "$ar_staging" >/dev/null 2>&1 || rm -rf -- "$ar_staging" 2>/dev/null || true
  fi
  ar_staging=""
}

ar_replaces_build=0
ar_prepare_rootfs() {  # $1: rootfs sha256
  local sha="$1" final digest old
  final="$ar_runtime_root/build-$sha"
  mkdir -p -- "$ar_runtime_root"
  [[ ! -L "$ar_runtime_root" ]] || ar_fail "$ar_runtime_root must not be a link."
  # A finished unpack is renamed into place only after the archive matched the manifest, so its presence is the proof.
  if [[ -d "$final" && ! -L "$final" ]]; then
    ar_rootfs_dir="$final"
  else
    ar_say "Checking linux/rootfs.tar.gz against artifact-manifest.json (first start of this build)..."
    digest="$(sha256sum -- "$ar_tarball" | cut -d' ' -f1)"
    [[ "$digest" == "$sha" ]] ||
      ar_fail "linux/rootfs.tar.gz does not match artifact-manifest.json; the portable folder is incomplete or changed."
    ar_staging="$ar_runtime_root/.staging-$sha-$$"
    trap 'ar_cleanup_staging' EXIT
    mkdir -m 0755 -- "$ar_staging"
    ar_say "Unpacking the Linux image into $ar_runtime_root (a few minutes)..."
    if ! ar_podman unshare tar --numeric-owner -xpzf "$ar_tarball" -C "$ar_staging" \
        --exclude='./dev/*' --exclude='dev/*'; then
      ar_cleanup_staging
      ar_fail "Unpacking linux/rootfs.tar.gz failed (is there enough free space in $ar_runtime_root?)."
    fi
    # The Windows host links /opt/app to its folder; here the portable folder is mounted there instead.
    ar_podman unshare sh -c 'if [ -L "$1/opt/app" ]; then rm -f -- "$1/opt/app"; fi; mkdir -p -- "$1/opt/app"' \
      ar-prepare "$ar_staging"
    mv -T -- "$ar_staging" "$final"
    ar_staging=""
    trap - EXIT
    ar_rootfs_dir="$final"
  fi
  # Interrupted unpacks are never a way back and go now. Earlier builds stay until this one answers
  # (ar_prune_replaced_builds); until then the previous build is still the way back.
  ar_replaces_build=0
  for old in "$ar_runtime_root"/build-* "$ar_runtime_root"/.staging-*; do
    [[ -e "$old" && "$old" != "$final" ]] || continue
    if [[ "$(basename -- "$old")" =~ ^build-[0-9a-f]{64}$ ]]; then
      ar_replaces_build=1
      continue
    fi
    [[ "$(basename -- "$old")" =~ ^\.staging-[0-9a-f]{64}-[0-9]+$ ]] || continue
    ar_say "Removing the interrupted unpack $(basename -- "$old")."
    ar_podman unshare rm -rf -- "$old" || printf 'agent-rocko: could not remove %s\n' "$old" >&2
  done
}

# Removes earlier builds only after the build in $1 answered with its identity. Housekeeping: skipped, never
# fatal, when another agent-rocko.sh holds the runtime lock.
ar_prune_replaced_builds() {  # $1: the ready build folder
  local old
  [[ -n "$1" && ! -L "$ar_lock_file" ]] || return 0
  exec 8>>"$ar_lock_file" || return 0
  if ! flock -n 8; then ar_unlock; return 0; fi
  for old in "$ar_runtime_root"/build-*; do
    [[ -e "$old" && "$old" != "$1" ]] || continue
    [[ "$(basename -- "$old")" =~ ^build-[0-9a-f]{64}$ ]] || continue
    ar_say "Removing the replaced Linux image $(basename -- "$old")."
    ar_podman unshare rm -rf -- "$old" || printf 'agent-rocko: could not remove %s\n' "$old" >&2
  done
  ar_unlock
}

# Before a different build first runs on existing data, keep a copy of linux-state/lib it can be restored from.
# Written under a temporary name and renamed when complete; only the newest few copies are kept.
ar_snapshot_root="$ar_state_dir/.pre-switch-snapshots"
ar_snapshot_keep=3
ar_snapshot_state_before_switch() {  # $1: the new build's rootfs sha256
  local sha="$1" lib="$ar_state_dir/lib" stamp target temporary old
  local -a snapshots=()
  [[ -d "$lib" && ! -L "$lib" ]] || return 0
  [[ -n "$(find "$lib" -mindepth 1 -maxdepth 1 -print -quit 2>/dev/null)" ]] || return 0
  [[ ! -L "$ar_snapshot_root" ]] || ar_fail "$ar_snapshot_root must not be a link."
  mkdir -p -m 0700 -- "$ar_snapshot_root"
  # The first copy taken before this build is the one that matters; a retried start keeps it.
  for old in "$ar_snapshot_root"/lib-*-before-build-"$sha".tar.gz; do
    [[ -f "$old" && ! -L "$old" ]] && return 0
  done
  for old in "$ar_snapshot_root"/.lib-*.tmp; do
    if [[ -f "$old" && ! -L "$old" ]]; then rm -f -- "$old"; fi
  done
  stamp="$(date +%s)"
  target="$ar_snapshot_root/lib-$stamp-before-build-$sha.tar.gz"
  temporary="$ar_snapshot_root/.lib-$stamp-$$.tmp"
  ar_say "Saving a copy of your Linux data before the first start of build-$sha..."
  if ! ar_podman unshare tar --numeric-owner -czf "$temporary" -C "$ar_state_dir" lib; then
    rm -f -- "$temporary"
    ar_fail "Could not save a copy of $lib before switching builds; nothing was started. Free some space and try again."
  fi
  mv -f -- "$temporary" "$target"
  # Names start with a fixed-width timestamp, so the sorted glob lists the oldest first.
  snapshots=("$ar_snapshot_root"/lib-*-before-build-*.tar.gz)
  while (( ${#snapshots[@]} > ar_snapshot_keep )); do
    rm -f -- "${snapshots[0]}"
    snapshots=("${snapshots[@]:1}")
  done
}

ar_prepare_state() {
  [[ ! -L "$ar_state_dir" ]] || ar_fail "$ar_state_dir must be a plain directory."
  if [[ ! -e "$ar_state_dir" ]]; then mkdir -m 0700 -- "$ar_state_dir"; fi
  [[ -d "$ar_state_dir" && ! -L "$ar_state_dir" ]] || ar_fail "$ar_state_dir must be a plain directory."
  chmod 0700 -- "$ar_state_dir"
  local sub
  for sub in lib cache log; do
    [[ ! -L "$ar_state_dir/$sub" ]] || ar_fail "$ar_state_dir/$sub must not be a link."
    ar_podman unshare mkdir -p -- "$ar_state_dir/$sub"
    ar_podman unshare chmod 0755 -- "$ar_state_dir/$sub"
  done
}

ar_lock() {
  mkdir -p -- "$ar_runtime_dir"
  [[ ! -L "$ar_lock_file" && ( ! -e "$ar_lock_file" || -f "$ar_lock_file" ) ]] ||
    ar_fail "$ar_lock_file must be a regular file, not a link."
  exec 8>>"$ar_lock_file"
  [[ ! -L "$ar_lock_file" && -f "/proc/$$/fd/8" && "$ar_lock_file" -ef "/proc/$$/fd/8" ]] ||
    ar_fail "$ar_lock_file changed while being opened."
  flock "$@" 8 || ar_fail "Another agent-rocko.sh is already starting, stopping or removing this runtime ($ar_runtime_dir)."
}
ar_unlock() { exec 8>&-; }

# ---- readiness and browser --------------------------------------------------------------------------------------
ar_fetch_identity() {  # $1: port, $2: build ID, $3: instance ID, $4: probe timeout
  # HTTPConnection goes directly to loopback (like curl --noproxy '*') and follows no redirects.
  timeout "$4" python3 -I -S - "$1" "$2" "$3" 2>/dev/null <<'PY'
import http.client, json, sys

port, build, instance = sys.argv[1:]
conn = http.client.HTTPConnection("127.0.0.1", int(port), timeout=3)
try:
    conn.request("GET", "/api/runtime-identity", headers={"Connection": "close"})
    with conn.getresponse() as response:
        if response.status != 200:
            sys.exit(1)
        raw = response.read(65537)
    if len(raw) > 65536:
        sys.exit(1)
    identity = json.loads(raw)
    if not isinstance(identity, dict) or any(identity.get(key) != value for key, value in (
        ("service_id", "agent_rocko"), ("build_id", build), ("instance_id", instance),
    )):
        sys.exit(1)
except (OSError, http.client.HTTPException, ValueError, RecursionError):
    sys.exit(1)
finally:
    conn.close()
PY
}

ar_wait_ready() {  # $1: container ID, $2: port, $3: build ID, $4: instance ID
  local cid="$1" started=$SECONDS limit=1800 next_notice=30 state="" remaining delay
  ar_say "Waiting for Agent Rocko to answer (the first start of a build takes longer)..."
  while (( SECONDS - started < limit )); do
    state="$(ar_container_state "$cid")" || return 2
    [[ "$state" == "running" ]] || break
    remaining=$((limit - (SECONDS - started)))
    (( remaining > 0 )) || break
    if ar_fetch_identity "$2" "$3" "$4" "$((remaining < 3 ? remaining : 3))"; then
      state="$(ar_container_state "$cid")" || return 2
      [[ "$state" == "running" ]] || break
      return 0
    fi
    delay=$((SECONDS - started))
    if (( delay >= next_notice )); then
      ar_say "Still starting ($delay s)..."
      next_notice=$((delay + 30))
    fi
    if (( delay < limit )); then sleep "$((limit - delay < 2 ? limit - delay : 2))"; fi
  done
  if [[ "$state" == "running" ]]; then
    printf 'agent-rocko: Agent Rocko did not provide its expected identity within %s seconds.\n' "$limit" >&2
  else
    printf 'agent-rocko: Agent Rocko stopped while starting.\n' >&2
  fi
  ar_show_logs "$cid"
  return 1
}

ar_open() {
  local url="$1" browser
  ar_say "Open $url in a browser on this computer."
  if (( ar_open_browser )) && [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]]; then
    for browser in chromium chromium-browser google-chrome google-chrome-stable brave-browser microsoft-edge; do
      if command -v "$browser" >/dev/null 2>&1; then
        "$browser" --app="$url" >/dev/null 2>&1 &
        disown 2>/dev/null || true
        return 0
      fi
    done
    if command -v xdg-open >/dev/null 2>&1; then
      xdg-open "$url" >/dev/null 2>&1 &
      disown 2>/dev/null || true
      return 0
    fi
  fi
}

# ---- commands ---------------------------------------------------------------------------------------------------
ar_status() {
  local cid state port build=""
  ar_need_podman
  cid="$(ar_container_id)"
  state="$(ar_container_state "$cid")"
  port="$ar_port"
  if [[ "$state" != "absent" ]]; then
    ar_read_container_metadata "$cid"
    port="${ar_live_port:-$ar_port}"
    build="$ar_live_build"
  fi
  if [[ -z "$build" && -f "$ar_manifest" && ! -L "$ar_manifest" ]]; then
    build="build-$( (ar_read_build_sha) 2>/dev/null || printf 'unknown')"
  fi
  printf 'State:       %s\n' "$state"
  printf 'Container:   %s\n' "$ar_container"
  printf 'Build:       %s\n' "${build:-unknown}"
  printf 'Runtime dir: %s\n' "$ar_runtime_dir"
  printf 'Address:     http://127.0.0.1:%s/\n' "$port"
}

ar_stop() {
  local cid
  ar_need_podman
  ar_lock -n
  cid="$(ar_container_id)"
  if [[ -z "$cid" ]]; then
    ar_say "Agent Rocko is not running."
    return 0
  fi
  ar_stop_container "$cid"
  ar_say "Agent Rocko stopped."
}

ar_remove() {
  local cid
  ar_need_podman
  ar_lock -n
  cid="$(ar_container_id)"
  ar_stop_container "$cid"
  if [[ -e "$ar_runtime_root" || -L "$ar_runtime_root" ]]; then
    [[ -d "$ar_runtime_root" && ! -L "$ar_runtime_root" ]] || ar_fail "$ar_runtime_root is not a plain folder; nothing removed."
    ar_say "Removing the unpacked Linux image $ar_runtime_root..."
    ar_podman unshare rm -rf -- "$ar_runtime_root"
  fi
  if (( ar_purge_state )) && [[ -e "$ar_state_dir" || -L "$ar_state_dir" ]]; then
    [[ -d "$ar_state_dir" && ! -L "$ar_state_dir" ]] || ar_fail "$ar_state_dir is not a plain folder; it was not removed."
    ar_say "Removing Agent Rocko's Linux data $ar_state_dir..."
    ar_podman unshare rm -rf -- "$ar_state_dir"
  elif [[ -e "$ar_state_dir" ]]; then
    ar_say "Kept your data in $ar_state_dir (add --purge-state to delete it)."
  fi
  ar_say "Removed."
}

ar_on_signal() {
  # Bash may deliver the trap before the launch assignment finishes. Resolve the ID first.
  if (( launching )); then interrupted=1; return; fi
  trap '' INT TERM HUP
  [[ -z "$waiter" ]] || kill "$waiter" 2>/dev/null || true
  ar_lock
  ar_stop_container "$cid"
  ar_say "Agent Rocko stopped."
  exit 0
}

ar_start() {
  local sha build_id state shm_args=() mem_kib cid instance_id launch_status=0
  local launching=1 interrupted=0 waiter=""
  ar_check_host
  local file
  for file in "$ar_entry" "$ar_tarball"; do
    [[ -f "$file" && ! -L "$file" ]] || ar_fail "$file is missing or unsafe; use the complete portable folder."
  done
  sha="$(ar_read_build_sha)"
  build_id="build-$sha"
  mkdir -p -- "$ar_runtime_dir" || ar_fail "Cannot create the runtime folder $ar_runtime_dir."
  ar_check_runtime_filesystem
  ar_check_gpu
  ar_lock -n

  cid="$(ar_container_id)"
  state="$(ar_container_state "$cid")"
  if [[ "$state" == "running" ]]; then
    ar_read_container_metadata "$cid"
    ar_unlock
    [[ "$ar_live_build" == "$build_id" && "$ar_live_instance" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$ &&
       "$ar_live_port" =~ ^[1-9][0-9]{3,4}$ ]] && (( ar_live_port >= 1024 && ar_live_port <= 65535 )) ||
      ar_fail "The running container has different or incomplete launch metadata. Stop it before starting this build."
    ar_wait_ready "$cid" "$ar_live_port" "$build_id" "$ar_live_instance" ||
      ar_fail "Could not confirm the running container's identity."
    ar_say "Agent Rocko is already running."
    ar_open "http://127.0.0.1:$ar_live_port/"
    return 0
  fi
  if [[ "$state" == "stopped" ]]; then
    ar_stop_container "$cid"
  fi
  if ar_port_in_use; then
    ar_fail "Port $ar_port is already in use on this computer. Stop what uses it or choose --port."
  fi

  ar_prepare_rootfs "$sha"
  ar_prepare_state
  if (( ar_replaces_build )); then ar_snapshot_state_before_switch "$sha"; fi
  # Shared memory sized like WSL's /dev/shm (half the RAM); it is a limit, not a reservation.
  mem_kib="$(awk '/^MemTotal:/ {print $2; exit}' /proc/meminfo 2>/dev/null || true)"
  if [[ "$mem_kib" =~ ^[0-9]+$ ]] && (( mem_kib > 131072 )); then
    shm_args=(--shm-size "$((mem_kib / 2048))m")
  fi

  instance_id="linux-$(date +%s%N)-$$"
  ar_say "Starting Agent Rocko $build_id..."
  trap ar_on_signal INT TERM HUP
  # Systemd mode mounts the private cgroup v2 hierarchy writable; PID 1 still receives SIGTERM.
  # Nested bwrap needs mount and namespace operations. Grant them via security opts and rootless caps,
  # keeping Podman's normal device set. GPUs are added only by the explicit CDI option below.
  # Keep stopped containers until their startup logs can be shown.
  cid="$(podman run -d \
    --name "$ar_container" \
    --rootfs \
    --userns=host --user=0:0 \
    --security-opt seccomp=unconfined --security-opt unmask=ALL \
    --security-opt label=disable --security-opt apparmor=unconfined --cap-add=ALL \
    --network host \
    --cgroupns private \
    --systemd=always --stop-signal SIGTERM \
    --tmpfs /run:rw,mode=0755 \
    "${shm_args[@]}" \
    -v "$ar_app_dir:/opt/app:ro" \
    -v "$ar_state_dir/lib:/var/lib/agent-rocko:rw" \
    -v "$ar_state_dir/cache:/var/cache/agent-rocko:rw" \
    -v "$ar_state_dir/log:/var/log/agent-rocko:rw" \
    -e "AR_HOST=127.0.0.1" \
    -e "AR_PORT=$ar_port" \
    -e "AR_HOST_PLATFORM=linux" \
    -e "AR_DISTRO_INSTANCE_ID=$instance_id" \
    -e "AR_PAYLOAD_FOLDER=/opt/app/config/product" \
    -e "AGENT_ROCKO_EXPECTED_BUILD_ID=$build_id" \
    "${ar_gpu_arguments[@]}" \
    "$ar_rootfs_dir" /bin/bash /opt/app/packaging/linux/container_entry.sh 8>&-)" || launch_status=$?
  if (( launch_status != 0 )) || [[ ! "$cid" =~ ^[0-9a-f]{64}$ ]]; then
    # A failed/interrupted Podman client may have created a container before printing its ID.
    if [[ ! "$cid" =~ ^[0-9a-f]{64}$ ]]; then
      cid="$(ar_container_id)"
      if [[ -n "$cid" ]]; then
        ar_read_container_metadata "$cid"
        if [[ "$ar_live_instance" != "$instance_id" ]]; then cid=""; fi
      fi
    fi
    if [[ -n "$cid" ]]; then ar_stop_container "$cid"; fi
    ar_fail "Podman could not start the container."
  fi
  ar_unlock
  launching=0
  if (( interrupted )); then ar_on_signal; fi

  if ! ar_wait_ready "$cid" "$ar_port" "$build_id" "$instance_id"; then
    trap '' INT TERM HUP
    ar_lock
    ar_stop_container "$cid"
    ar_fail_status=1 ar_fail "Agent Rocko did not start."
  fi
  ar_say "Agent Rocko is ready."
  ar_prune_replaced_builds "$ar_rootfs_dir"
  ar_open "http://127.0.0.1:$ar_port/"
  if (( ar_detach )); then
    trap - INT TERM HUP
    ar_say "Running in the background. Stop it with: bash ./agent-rocko.sh stop${ar_runtime_arg:+ --runtime-dir \"$ar_runtime_dir\"}"
    return 0
  fi

  ar_say "Press Ctrl+C to stop Agent Rocko."
  podman wait "$cid" >/dev/null 8>&- &
  waiter=$!
  wait "$waiter" || true
  trap '' INT TERM HUP
  # The container ended by itself (for example, Shut down in the app).
  ar_lock
  state="$(ar_container_state "$cid")"
  [[ "$state" != "running" ]] || ar_fail "Podman wait ended while container $cid was still running."
  ar_stop_container "$cid"
  ar_say "Agent Rocko stopped."
}

case "$ar_command" in
  start) ar_start ;;
  stop) ar_stop ;;
  status) ar_status ;;
  remove) ar_remove ;;
esac
