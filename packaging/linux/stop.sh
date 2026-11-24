#!/usr/bin/env bash
set -Eeuo pipefail

AR_RUN_ROOT="${AR_RUN_ROOT:-/run/agent-rocko}"
AR_STATE_ROOT="${AR_STATE_ROOT:-/var/lib/agent-rocko}"
AR_LOG_ROOT="${AR_LOG_ROOT:-/var/log/agent-rocko}"
AR_PYTHON="${AR_PYTHON:-/usr/local/bin/python3.14}"
AR_INSTALLED_SOURCE="${AR_INSTALLED_SOURCE:-/usr/local/share/agent-rocko/source}"
pid_file="$AR_RUN_ROOT/supervisor.pid"
instance_file="$AR_RUN_ROOT/distro-instance-id"

shutdown_runtime() {
  if [[ ! -x "$AR_PYTHON" ]]; then
    echo "Agent Rocko Python is unavailable; exact shutdown cannot run." >&2
    return 1
  fi
  export AR_RUN_ROOT AR_STATE_ROOT AR_LOG_ROOT AR_PYTHON AR_INSTALLED_SOURCE
  export AR_DISTRO_INSTANCE_ID AR_WORKLOAD_CGROUP AR_CGROUP_V2_ROOT
  export AR_REQUIRE_CGROUP_V2
  export PYTHONNOUSERSITE=1
  env -u PYTHONPATH "$AR_PYTHON" -m agent_rocko.cli distro shutdown
}

if [[ ! -r "$instance_file" && ! -r "$pid_file" ]]; then
  echo "Agent Rocko is not running."
  exit 0
fi
if [[ ! -r "$instance_file" ]]; then
  echo "Agent Rocko supervisor exists without an instance identity; refusing guesswork." >&2
  exit 2
fi

IFS= read -r AR_DISTRO_INSTANCE_ID < "$instance_file"
if [[ ! "$AR_DISTRO_INSTANCE_ID" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$ ]]; then
  echo "Refusing invalid Agent Rocko distro instance ID." >&2
  exit 2
fi
if [[ -r /sys/fs/cgroup/cgroup.controllers ]]; then
  AR_CGROUP_V2_ROOT="/sys/fs/cgroup"
elif [[ -r /sys/fs/cgroup/unified/cgroup.controllers ]]; then
  AR_CGROUP_V2_ROOT="/sys/fs/cgroup/unified"
else
  echo "Agent Rocko cannot find its cgroup-v2 hierarchy." >&2
  exit 2
fi
AR_WORKLOAD_CGROUP="$AR_CGROUP_V2_ROOT/agent-rocko/$AR_DISTRO_INSTANCE_ID/workloads"
AR_REQUIRE_CGROUP_V2=1

pid=""
if [[ -r "$pid_file" ]]; then
  IFS= read -r pid < "$pid_file"
  if [[ ! "$pid" =~ ^[0-9]+$ || "$pid" -le 1 ]]; then
    echo "Refusing invalid Agent Rocko supervisor PID: $pid" >&2
    exit 2
  fi
fi

if [[ -n "$pid" ]]; then
  kill -TERM "$pid" 2>/dev/null || true
  for _ in {1..200}; do
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.1
  done
fi

shutdown_status=0
shutdown_runtime || shutdown_status=$?

if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
  kill -KILL "$pid" 2>/dev/null || true
  for _ in {1..20}; do
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.1
  done
fi

supervisor_survived=0
if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
  supervisor_survived=1
  echo "Agent Rocko supervisor survived exact shutdown: $pid" >&2
fi

cgroup_survivors=()
if [[ -r "$AR_WORKLOAD_CGROUP/cgroup.procs" ]]; then
  mapfile -t cgroup_survivors < "$AR_WORKLOAD_CGROUP/cgroup.procs"
fi
if (( ${#cgroup_survivors[@]} )); then
  echo "Agent Rocko cgroup still contains processes: ${cgroup_survivors[*]}" >&2
fi

if [[ "$shutdown_status" -eq 0 && "$supervisor_survived" -eq 0 && \
      "${#cgroup_survivors[@]}" -eq 0 ]]; then
  rm -f -- "$pid_file" "$instance_file"
  rmdir -- "$AR_WORKLOAD_CGROUP" 2>/dev/null || true
  rmdir -- "$AR_CGROUP_V2_ROOT/agent-rocko/$AR_DISTRO_INSTANCE_ID" 2>/dev/null || true
  exit 0
fi

exit 1
