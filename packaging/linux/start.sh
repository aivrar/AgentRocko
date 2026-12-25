#!/usr/bin/env bash
set -Eeuo pipefail

# Fixed, content-free markers separate shell preparation from Python serve time.
# EPOCHREALTIME is a Bash builtin, so tracing adds no helper processes.
ar_bootstrap_stage() {
  printf '[agent-rocko-bootstrap] stage=%s at=%s\n' "$1" "$EPOCHREALTIME" >&2
}
ar_bootstrap_stage entered

AR_STATE_ROOT="${AR_STATE_ROOT:-/var/lib/agent-rocko}"
if [[ -e "$AR_STATE_ROOT/application-updates/pending.json" || -e "$AR_STATE_ROOT/model-storage-migration.json" || -e "$AR_STATE_ROOT/runtime-storage-migration.json" ]]; then
  echo "An interrupted application update or storage migration requires recovery before AR can start." >&2
  exit 7
fi
AR_CACHE_ROOT="${AR_CACHE_ROOT:-/var/cache/agent-rocko}"
AR_RUN_ROOT="${AR_RUN_ROOT:-/run/agent-rocko}"
AR_LOG_ROOT="${AR_LOG_ROOT:-/var/log/agent-rocko}"
AR_CHECKPOINT="${AR_CHECKPOINT:-$AR_STATE_ROOT/repository-slice.json}"
AR_HOST="${AR_HOST:-127.0.0.1}"
AR_PORT="${AR_PORT:-10190}"
AR_INSTALLED_SOURCE="/usr/local/share/agent-rocko/source"
AR_PYTHON="/usr/local/bin/python3.14"
AR_INSTALLED_BUILD_ID_FILE="/etc/agent-rocko-build-id"
AR_ENABLE_GLOBAL_RESOURCE_BROKER=1
AR_GLOBAL_RESOURCE_CONFIG="${AR_GLOBAL_RESOURCE_CONFIG:-$AR_STATE_ROOT/resources/config.json}"
AR_GLOBAL_RESOURCE_DATABASE="${AR_GLOBAL_RESOURCE_DATABASE:-$AR_STATE_ROOT/resources/global.sqlite3}"

installed_build_id=""
if [[ -f "$AR_INSTALLED_BUILD_ID_FILE" && ! -L "$AR_INSTALLED_BUILD_ID_FILE" ]]; then
  installed_build_id_bytes="$(stat -c '%s' -- "$AR_INSTALLED_BUILD_ID_FILE")"
  if [[ ! "$installed_build_id_bytes" =~ ^[0-9]+$ || \
        "$installed_build_id_bytes" -lt 2 || "$installed_build_id_bytes" -gt 257 ]]; then
    echo "Refusing Agent Rocko installed build identity outside its byte bound." >&2
    exit 2
  fi
  installed_build_id="$(tr -d '\r\n' < "$AR_INSTALLED_BUILD_ID_FILE")"
fi
AR_BUILD_ID="${AR_BUILD_ID:-${AGENT_ROCKO_EXPECTED_BUILD_ID:-${installed_build_id:-release-0.1.0}}}"

install -d -m 0755 "$AR_STATE_ROOT" "$AR_CACHE_ROOT" "$AR_RUN_ROOT" "$AR_LOG_ROOT"

if [[ ! "$AR_BUILD_ID" =~ ^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$ ]]; then
  echo "Refusing invalid Agent Rocko build ID." >&2
  exit 2
fi
if [[ -n "${AGENT_ROCKO_EXPECTED_BUILD_ID:-}" && \
      "$AR_BUILD_ID" != "$AGENT_ROCKO_EXPECTED_BUILD_ID" ]]; then
  echo "Refusing Agent Rocko build ID that differs from guardian authority." >&2
  exit 2
fi
if [[ -n "$installed_build_id" && "$AR_BUILD_ID" != "$installed_build_id" ]]; then
  echo "Refusing stale Agent Rocko Linux source/rootfs identity." >&2
  exit 2
fi
if [[ -n "${AGENT_ROCKO_EXPECTED_BUILD_ID:-}" && -z "$installed_build_id" ]]; then
  echo "Refusing guardian launch without an installed Linux build identity." >&2
  exit 2
fi

if [[ -n "${AGENT_ROCKO_RECOVERY_HANDOFF_PATH:-}" || \
      -n "${AGENT_ROCKO_RECOVERY_HANDOFF_ACK_PATH:-}" || \
      -n "${AGENT_ROCKO_RECOVERY_HANDOFF_SHA256:-}" ]]; then
  if [[ -z "${AGENT_ROCKO_RECOVERY_HANDOFF_PATH:-}" || \
        -z "${AGENT_ROCKO_RECOVERY_HANDOFF_ACK_PATH:-}" || \
        ! "${AGENT_ROCKO_RECOVERY_HANDOFF_SHA256:-}" =~ ^[0-9a-f]{64}$ || \
        ! -f "$AGENT_ROCKO_RECOVERY_HANDOFF_PATH" || \
        -L "$AGENT_ROCKO_RECOVERY_HANDOFF_PATH" ]]; then
    echo "Refusing incomplete or unsafe guardian recovery handoff." >&2
    exit 2
  fi
  handoff_bytes="$(stat -c '%s' -- "$AGENT_ROCKO_RECOVERY_HANDOFF_PATH")"
  if [[ ! "$handoff_bytes" =~ ^[0-9]+$ || "$handoff_bytes" -lt 1 || \
        "$handoff_bytes" -gt 65536 ]]; then
    echo "Refusing guardian recovery handoff outside its byte bound." >&2
    exit 2
  fi
  handoff_sha256="$(sha256sum -- "$AGENT_ROCKO_RECOVERY_HANDOFF_PATH" | cut -d' ' -f1)"
  if [[ "$handoff_sha256" != "$AGENT_ROCKO_RECOVERY_HANDOFF_SHA256" ]]; then
    echo "Refusing guardian recovery handoff with a mismatched hash." >&2
    exit 2
  fi
  recovery_inbox="$AR_STATE_ROOT/recovery-inbox"
  install -d -m 0700 "$recovery_inbox"
  recovery_target="$recovery_inbox/$handoff_sha256.json"
  recovery_temporary="$recovery_inbox/.$handoff_sha256.$$.tmp"
  install -m 0600 "$AGENT_ROCKO_RECOVERY_HANDOFF_PATH" "$recovery_temporary"
  mv -f -- "$recovery_temporary" "$recovery_target"
  ack_temporary="$AGENT_ROCKO_RECOVERY_HANDOFF_ACK_PATH.$$.tmp"
  printf '%s\n' "$handoff_sha256" > "$ack_temporary"
  mv -f -- "$ack_temporary" "$AGENT_ROCKO_RECOVERY_HANDOFF_ACK_PATH"
  export AR_RECOVERY_HANDOFF_LOCAL="$recovery_target"
fi

exec 9>"$AR_RUN_ROOT/supervisor.lock"
if ! flock -n 9; then
  echo "Agent Rocko is already running for this distro." >&2
  exit 2
fi
if [[ -e "$AR_STATE_ROOT/application-updates/pending.json" || -e "$AR_STATE_ROOT/model-storage-migration.json" || -e "$AR_STATE_ROOT/runtime-storage-migration.json" ]]; then
  echo "An interrupted application update or model migration requires recovery before AR can start." >&2
  exit 7
fi
if [[ -e "$AR_STATE_ROOT/model-storage.json" ]]; then
  "$AR_PYTHON" -I -B "$AR_INSTALLED_SOURCE/packaging/linux/model_volume.py" verify \
    --configuration "$AR_STATE_ROOT/model-storage.json"
fi
# Read one saved revision before constructing routes and their shared budgets.
# These are NUL-delimited allowlisted values, never sourced or evaluated as code.
settings_environment_file="$(mktemp -- "$AR_RUN_ROOT/harness-settings.XXXXXX")"
if ! "$AR_PYTHON" -I -B "$AR_INSTALLED_SOURCE/packaging/linux/read_harness_settings.py" \
    --state-root "$AR_STATE_ROOT" > "$settings_environment_file"; then
  rm -f -- "$settings_environment_file"
  echo "Refusing invalid saved harness settings." >&2
  exit 2
fi
while IFS= read -r -d '' setting_name && IFS= read -r -d '' setting_value; do
  export "$setting_name=$setting_value"
done < "$settings_environment_file"
ar_bootstrap_stage settings
rm -f -- "$settings_environment_file"
resource_configuration_arguments=(
  --output "$AR_GLOBAL_RESOURCE_CONFIG"
  --database "$AR_GLOBAL_RESOURCE_DATABASE"
)
model_harness_enable="${AR_ENABLE_MODEL_HARNESS:-0}"
case "${model_harness_enable,,}" in
  1|true|yes|on)
    worker_transport="${AR_HARNESS_WORKER_TRANSPORT:-openai_compatible}"
    reviewer_transport="${AR_HARNESS_REVIEWER_TRANSPORT:-openai_compatible}"
    case "${worker_transport,,}" in
      codex_cli) worker_provider_id="openai.codex-cli" ;;
      grok_cli) worker_provider_id="xai.grok-cli" ;;
      claude_agent_sdk) worker_provider_id="anthropic.claude-sdk" ;;
      antigravity_cli) worker_provider_id="google.antigravity-cli" ;;
      openai_compatible) worker_provider_id="${AR_HARNESS_WORKER_PROVIDER_ID:-worker}" ;;
      *) echo "Refusing unsupported Agent Rocko worker transport." >&2; exit 2 ;;
    esac
    case "${reviewer_transport,,}" in
      codex_cli) reviewer_provider_id="openai.codex-cli" ;;
      grok_cli) reviewer_provider_id="xai.grok-cli" ;;
      claude_agent_sdk) reviewer_provider_id="anthropic.claude-sdk" ;;
      antigravity_cli) reviewer_provider_id="google.antigravity-cli" ;;
      openai_compatible) reviewer_provider_id="${AR_HARNESS_REVIEWER_PROVIDER_ID:-reviewer}" ;;
      *) echo "Refusing unsupported Agent Rocko reviewer transport." >&2; exit 2 ;;
    esac
    resource_configuration_arguments+=(
      --phase-provider "chat=$worker_provider_id"
      --phase-provider "worker=$worker_provider_id"
      --phase-provider "reviewer=$reviewer_provider_id"
      --background-slots "${AR_HARNESS_BACKGROUND_SLOTS:-1}"
    )
    ;;
esac
# Server routes need their configured budgets even without a primary chat model.
# Explicit provider=count entries are passed as data, never evaluated as code.
read -r -a pool_provider_slots <<< "${AR_HARNESS_POOL_PROVIDER_SLOTS:-}"
for pool_provider_slot in "${pool_provider_slots[@]}"; do
  resource_configuration_arguments+=(--pool-provider-slot "$pool_provider_slot")
done
# The launcher can inherit a workspace cwd and PYTHONPATH. Product startup must
# use installed packages, including these bootstrap scripts' imports.
"$AR_PYTHON" -I -B "$AR_INSTALLED_SOURCE/packaging/linux/configure_resources.py" \
  "${resource_configuration_arguments[@]}"
ar_bootstrap_stage resources

AR_DISTRO_INSTANCE_ID="${AR_DISTRO_INSTANCE_ID:-distro-$(date +%s%N)-$$}"
if [[ ! "$AR_DISTRO_INSTANCE_ID" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$ ]]; then
  echo "Refusing invalid Agent Rocko distro instance ID." >&2
  exit 2
fi
if [[ -r /sys/fs/cgroup/cgroup.controllers ]]; then
  AR_CGROUP_V2_ROOT="/sys/fs/cgroup"
elif [[ -r /sys/fs/cgroup/unified/cgroup.controllers ]]; then
  AR_CGROUP_V2_ROOT="/sys/fs/cgroup/unified"
else
  echo "Agent Rocko requires a cgroup-v2 hierarchy." >&2
  exit 2
fi
expected_cgroup="$AR_CGROUP_V2_ROOT/agent-rocko/$AR_DISTRO_INSTANCE_ID/workloads"
AR_WORKLOAD_CGROUP="${AR_WORKLOAD_CGROUP:-$expected_cgroup}"
if [[ "$AR_WORKLOAD_CGROUP" != "$expected_cgroup" ]]; then
  echo "Refusing workload cgroup outside the exact Agent Rocko instance." >&2
  exit 2
fi
install -d -m 0755 "$AR_WORKLOAD_CGROUP"
if [[ ! -w "$AR_WORKLOAD_CGROUP/cgroup.procs" || \
      ! -w "$AR_WORKLOAD_CGROUP/cgroup.kill" ]]; then
  echo "Agent Rocko requires writable cgroup.procs and cgroup.kill controls." >&2
  exit 2
fi

instance_file="$AR_RUN_ROOT/distro-instance-id"
instance_temporary="$AR_RUN_ROOT/.distro-instance-id.$$"
pid_file="$AR_RUN_ROOT/supervisor.pid"
pid_temporary="$AR_RUN_ROOT/.supervisor.pid.$$"
source_update_root_file="$AR_RUN_ROOT/source-update-root"
source_update_root_temporary="$AR_RUN_ROOT/.source-update-root.$$"

# Keep the guardian's application-source folder for stop.sh: a stop request can
# arrive without it, and shutdown still records its state word in that folder.
persist_source_update_root() {
  local root="${AGENT_ROCKO_SOURCE_UPDATE_ROOT:-}"
  rm -f -- "$source_update_root_file"
  [[ -n "$root" ]] || return 0
  if [[ "$root" == *$'\n'* || "$root" != /* || -L "$root" || ! -d "$root" ]]; then
    echo "Ignoring an invalid guardian source-update folder." >&2
    return 0
  fi
  (umask 077 && printf '%s\n' "$root" > "$source_update_root_temporary")
  chmod 0600 -- "$source_update_root_temporary"
  mv -f -- "$source_update_root_temporary" "$source_update_root_file"
}

cleanup_start_failure() {
  status=$?
  rm -f -- "$instance_temporary" "$pid_temporary" "$source_update_root_temporary"
  if [[ "$status" -ne 0 ]]; then
    rm -f -- "$instance_file" "$pid_file" "$source_update_root_file"
    rmdir -- "$AR_WORKLOAD_CGROUP" 2>/dev/null || true
    rmdir -- "$AR_CGROUP_V2_ROOT/agent-rocko/$AR_DISTRO_INSTANCE_ID" 2>/dev/null || true
  fi
  exit "$status"
}
trap cleanup_start_failure EXIT

printf '%s\n' "$AR_DISTRO_INSTANCE_ID" > "$instance_temporary"
mv -f -- "$instance_temporary" "$instance_file"
persist_source_update_root
"$AR_PYTHON" -I -B "$AR_INSTALLED_SOURCE/packaging/linux/initialize_state.py" \
  --checkpoint "$AR_CHECKPOINT"
ar_bootstrap_stage checkpoint

printf '%s\n' "$$" > "$pid_temporary"
mv -f -- "$pid_temporary" "$pid_file"
export PYTHONNOUSERSITE=1
export PYTHONDONTWRITEBYTECODE=1
export AR_ENABLE_EMBEDDED_ENGINES="${AR_ENABLE_EMBEDDED_ENGINES:-0}"
export AR_REQUIRE_CGROUP_V2=1
export AR_STATE_ROOT AR_CACHE_ROOT AR_RUN_ROOT AR_LOG_ROOT AR_CHECKPOINT AR_HOST AR_PORT
export AR_DISTRO_INSTANCE_ID AR_WORKLOAD_CGROUP
export AR_CGROUP_V2_ROOT
export AR_INSTALLED_SOURCE
export AR_PYTHON
export AR_ENABLE_GLOBAL_RESOURCE_BROKER AR_GLOBAL_RESOURCE_CONFIG
export AR_GLOBAL_RESOURCE_DATABASE
export AR_BUILD_ID
# Trace early interpreter failures to stderr, then retain service fatal traces in
# a separate bounded archive that the native launcher's log truncation cannot erase.
# Baby step 8: the server starts through the wrapper on the selected Python environment (python_environment_use
# checks it and repairs it at most once); with no usable selection it starts exactly as before.
export AR_PYTHON_ENVIRONMENT_START=1
ar_python_environment="$("$AR_PYTHON" -I -B -m agent_rocko.python_environment_use server-environment)" || ar_python_environment=""
if [[ -n "$ar_python_environment" ]]; then
  ar_bootstrap_stage python_serve_environment
  exec "$ar_python_environment/bin/python" -B -X faulthandler \
    "$AR_INSTALLED_SOURCE/packaging/linux/run_service.py" serve \
    --checkpoint "$AR_CHECKPOINT" --host "$AR_HOST" --port "$AR_PORT"
fi
ar_bootstrap_stage python_serve
exec "$AR_PYTHON" -I -B -X faulthandler "$AR_INSTALLED_SOURCE/packaging/linux/run_service.py" serve \
  --checkpoint "$AR_CHECKPOINT" \
  --host "$AR_HOST" \
  --port "$AR_PORT"
