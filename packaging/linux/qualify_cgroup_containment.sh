#!/usr/bin/env bash
set -Eeuo pipefail

if [[ "$(id -u)" -ne 0 ]]; then
  echo "cgroup containment qualification requires root" >&2
  exit 2
fi

if [[ -r /sys/fs/cgroup/cgroup.controllers ]]; then
  cgroup_root="/sys/fs/cgroup"
elif [[ -r /sys/fs/cgroup/unified/cgroup.controllers ]]; then
  cgroup_root="/sys/fs/cgroup/unified"
else
  echo "cgroup-v2 hierarchy is unavailable" >&2
  exit 2
fi

instance_id="qualification-$$"
instance_root="$cgroup_root/agent-rocko/$instance_id"
leaf="$instance_root/workloads"
child=""

cleanup() {
  if [[ -n "$child" ]] && kill -0 "$child" 2>/dev/null; then
    kill -KILL "$child" 2>/dev/null || true
    wait "$child" 2>/dev/null || true
  fi
  rmdir -- "$leaf" 2>/dev/null || true
  rmdir -- "$instance_root" 2>/dev/null || true
  rmdir -- "$cgroup_root/agent-rocko" 2>/dev/null || true
}
trap cleanup EXIT

install -d -m 0755 "$leaf"
if [[ ! -w "$leaf/cgroup.procs" || ! -w "$leaf/cgroup.kill" ]]; then
  echo "cgroup-v2 leaf lacks writable process and atomic-kill controls" >&2
  exit 2
fi

sleep 60 &
child=$!
printf '%s\n' "$child" > "$leaf/cgroup.procs"
if ! grep -Fxq "$child" "$leaf/cgroup.procs"; then
  echo "child did not enter the exact qualification leaf" >&2
  exit 1
fi

printf '1\n' > "$leaf/cgroup.kill"
for _ in {1..50}; do
  [[ ! -s "$leaf/cgroup.procs" ]] && break
  sleep 0.02
done
if [[ -s "$leaf/cgroup.procs" ]]; then
  echo "atomic cgroup kill left a surviving process" >&2
  exit 1
fi
wait "$child" 2>/dev/null || true

printf '{"cgroup_root":"%s","exact_child_attached":true,"atomic_kill":true,"survivors":0}\n' \
  "$cgroup_root"
