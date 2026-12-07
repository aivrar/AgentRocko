#!/usr/bin/env bash
set -Eeuo pipefail

AR_RUN_ROOT="${AR_RUN_ROOT:-/run/agent-rocko}"
AR_STATE_ROOT="${AR_STATE_ROOT:-/var/lib/agent-rocko}"
AR_LOG_ROOT="${AR_LOG_ROOT:-/var/log/agent-rocko}"
AR_PYTHON="${AR_PYTHON:-/usr/local/bin/python3.14}"
AR_INSTALLED_SOURCE="${AR_INSTALLED_SOURCE:-/usr/local/share/agent-rocko/source}"
pid_file="$AR_RUN_ROOT/supervisor.pid"
lock_file="$AR_RUN_ROOT/supervisor.lock"
instance_file="$AR_RUN_ROOT/distro-instance-id"
source_update_root_file="$AR_RUN_ROOT/source-update-root"
supervisor_script="$AR_INSTALLED_SOURCE/packaging/linux/run_service.py"

# True only while a process holds start.sh's supervisor.lock. If this shell can
# take the lock, no supervisor is running and a recorded PID is stale.
supervisor_lock_held() {
  [[ -e "$lock_file" ]] || return 1
  ! ( flock -n 9 ) 9>>"$lock_file"
}

# True only when PID is this installation's supervisor: the exact
# run_service.py ... serve invocation start.sh and the source updater use.
# Checked before every signal, so a reused PID is never signalled.
supervisor_matches() {
  local cmdline="/proc/$1/cmdline" argument saw_script=0
  local -a argv=()
  [[ -r "$cmdline" ]] || return 1
  mapfile -d '' -t argv 2>/dev/null < "$cmdline" || return 1
  for argument in "${argv[@]}"; do
    if [[ "$argument" == "$supervisor_script" ]]; then
      saw_script=1
    elif [[ "$saw_script" -eq 1 && "$argument" == serve ]]; then
      return 0
    fi
  done
  return 1
}

supervisor_alive() {
  kill -0 "$1" 2>/dev/null && supervisor_matches "$1"
}

# A stop request without the guardian's application-source folder reuses the one
# start.sh kept, so shutdown can still record its state word there. An explicitly
# passed folder wins; a linked, relative or missing saved folder is ignored.
load_source_update_root() {
  local root=""
  if [[ -z "${AGENT_ROCKO_SOURCE_UPDATE_ROOT:-}" && -f "$source_update_root_file" && \
        -r "$source_update_root_file" && ! -L "$source_update_root_file" ]]; then
    IFS= read -r root < "$source_update_root_file" || true
    if [[ -n "$root" && "$root" == /* && ! -L "$root" && -d "$root" ]]; then
      AGENT_ROCKO_SOURCE_UPDATE_ROOT="$root"
    fi
  fi
  if [[ -n "${AGENT_ROCKO_SOURCE_UPDATE_ROOT:-}" ]]; then
    export AGENT_ROCKO_SOURCE_UPDATE_ROOT
  fi
}

shutdown_runtime() {
  if [[ ! -x "$AR_PYTHON" ]]; then
    echo "Agent Rocko Python is unavailable; exact shutdown cannot run." >&2
    return 1
  fi
  export AR_RUN_ROOT AR_STATE_ROOT AR_LOG_ROOT AR_PYTHON AR_INSTALLED_SOURCE
  export AR_DISTRO_INSTANCE_ID AR_WORKLOAD_CGROUP AR_CGROUP_V2_ROOT
  export AR_REQUIRE_CGROUP_V2
  export PYTHONNOUSERSITE=1
  load_source_update_root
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

pid=""
if [[ -r "$pid_file" ]]; then
  IFS= read -r pid < "$pid_file"
  if [[ ! "$pid" =~ ^[0-9]+$ || "$pid" -le 1 ]]; then
    echo "Refusing invalid Agent Rocko supervisor PID: $pid" >&2
    exit 2
  fi
  if ! supervisor_lock_held; then
    # No supervisor holds the lock: the PID may now belong to anything else.
    echo "Agent Rocko supervisor is not running; removing its stale PID record."
    rm -f -- "$pid_file"
    pid=""
  elif ! kill -0 "$pid" 2>/dev/null; then
    pid=""
  elif ! supervisor_matches "$pid"; then
    echo "Recorded PID $pid is not the Agent Rocko supervisor; refusing to signal it." >&2
    exit 2
  fi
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

if [[ -n "$pid" ]] && supervisor_alive "$pid"; then
  kill -TERM "$pid" 2>/dev/null || true
  for _ in {1..200}; do
    supervisor_alive "$pid" || break
    sleep 0.1
  done
fi

shutdown_status=0
shutdown_runtime || shutdown_status=$?

if [[ -n "$pid" ]] && supervisor_alive "$pid"; then
  kill -KILL "$pid" 2>/dev/null || true
  for _ in {1..20}; do
    supervisor_alive "$pid" || break
    sleep 0.1
  done
fi

supervisor_survived=0
if [[ -n "$pid" ]] && supervisor_alive "$pid"; then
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
  rm -f -- "$pid_file" "$instance_file" "$source_update_root_file"
  rmdir -- "$AR_WORKLOAD_CGROUP" 2>/dev/null || true
  rmdir -- "$AR_CGROUP_V2_ROOT/agent-rocko/$AR_DISTRO_INSTANCE_ID" 2>/dev/null || true
  exit 0
fi

exit 1
