#!/usr/bin/env bash
# =============================================================================
# TTS Server — Master Setup Script
# Called by the Linux Template during first run inside WSL2.
# Runs as root — no sudo needed.
# =============================================================================

set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_DIR="$(dirname "$SCRIPT_DIR")"

# This app owns one dedicated WSL distribution whose VHDX lives beside the
# Windows app on E:. Refuse to provision a default Ubuntu (or another Linbox)
# because /opt is distro-local and a wrong launch would silently duplicate the
# venv, package caches, and models into that distro's backing disk.
EXPECTED_WSL_DISTRO="linbox-TTS_Server"
EXPECTED_APP_DIR="/mnt/e/tts_server"
if [ "${WSL_DISTRO_NAME:-}" != "$EXPECTED_WSL_DISTRO" ]; then
    echo "ERROR: TTS Server setup must run in $EXPECTED_WSL_DISTRO; current distro is ${WSL_DISTRO_NAME:-unknown}." >&2
    exit 78
fi
if [ "$APP_DIR" != "$EXPECTED_APP_DIR" ]; then
    echo "ERROR: TTS Server must be launched from $EXPECTED_APP_DIR; resolved app directory is $APP_DIR." >&2
    exit 78
fi

# A distro name is global to the Windows user. If this folder was copied or
# moved while an older registration with the same name still exists, WSL would
# otherwise mount that older VHDX. Ask the host-side portable launcher to verify
# that the registered BasePath is exactly E:\tts_server\wsl before any /opt write.
if ! command -v powershell.exe >/dev/null 2>&1; then
    echo "ERROR: Windows PowerShell interop is unavailable; cannot verify the Linbox VHDX location." >&2
    exit 78
fi
PREFLIGHT_WIN_PATH="$(wslpath -w "$APP_DIR/Start-TTSServer.ps1")"
if ! powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass \
        -File "$PREFLIGHT_WIN_PATH" -VerifyOnly >/dev/null; then
    echo "ERROR: Linbox registration preflight failed; refusing to write inside this distro." >&2
    exit 78
fi

OUTPUT_DIR="$APP_DIR/output"
RUN_DIR="$OUTPUT_DIR/run"
SECRETS_DIR="$APP_DIR/secrets"
DISCOVERY_DIR="$RUN_DIR/registry"

# All caches, model weights, pip wheels, and Python venv live INSIDE the WSL
# ext4 filesystem (under /opt/tts_server). Only user-facing artifacts (voices,
# outputs, project folders, run-time files like the API token) stay on the
# Windows-mounted app folder. This keeps the hot path off 9P/drvfs.
OPT_DIR="/opt/tts_server"
CACHE_DIR="$OPT_DIR/cache"
mkdir -p "$RUN_DIR" "$CACHE_DIR" "$SECRETS_DIR" "$DISCOVERY_DIR"
export HOME="$CACHE_DIR/home"
export XDG_CACHE_HOME="$CACHE_DIR/xdg-cache"
export XDG_DATA_HOME="$CACHE_DIR/xdg-data"
export XDG_CONFIG_HOME="$CACHE_DIR/xdg-config"
export XDG_STATE_HOME="$CACHE_DIR/xdg-state"
export PIP_CACHE_DIR="$CACHE_DIR/pip"
export TMPDIR="$CACHE_DIR/tmp"
export PATH="/opt/tts_server/venv/bin:/usr/local/cuda/bin:/usr/lib/wsl/lib:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
export PYTHONNOUSERSITE=1
export NUMBA_CACHE_DIR="$CACHE_DIR/numba"
export TRITON_CACHE_DIR="$CACHE_DIR/triton"
export CUDA_CACHE_PATH="$CACHE_DIR/cuda"
export TORCHINDUCTOR_CACHE_DIR="$CACHE_DIR/torchinductor"
export MPLCONFIGDIR="$CACHE_DIR/matplotlib"
mkdir -p "$HOME" "$XDG_CACHE_HOME" "$XDG_DATA_HOME" "$XDG_CONFIG_HOME" \
         "$XDG_STATE_HOME" "$PIP_CACHE_DIR" "$TMPDIR" "$NUMBA_CACHE_DIR" \
         "$TRITON_CACHE_DIR" "$CUDA_CACHE_PATH" "$TORCHINDUCTOR_CACHE_DIR" \
         "$MPLCONFIGDIR"

# Concurrency lock — prevent parallel setup/install runs
LOCK_FILE="$RUN_DIR/tts_setup.lock"
exec 9>"$LOCK_FILE"
if ! flock -n 9; then
    echo "ERROR: Another setup/install process is already running"
    exit 1
fi

# Debug log
DEBUG_LOG="$RUN_DIR/tts_server_setup.log"
# tee runs as a process-substitution child that bash does NOT wait for on exit,
# so without this the tail of the log (often the final error before an abort) is
# frequently lost. Capture tee's PID, then on every exit path close our stdout/
# stderr so tee sees EOF and flushes, and wait for it before the process tears
# down. The trap is set BEFORE redirection so it is in place for all exit paths.
trap 'exec >&- 2>&-; [ -n "${TEE_PID:-}" ] && wait "$TEE_PID" 2>/dev/null' EXIT
exec > >(tee -a "$DEBUG_LOG") 2>&1
TEE_PID=$!

echo "============================================"
echo "  TTS Server — Environment Setup"
echo "  $(date)"
echo "============================================"
echo "Debug log: $DEBUG_LOG"
echo "Shell: $SHELL / bash $BASH_VERSION"
echo "User: $(whoami) / UID=$(id -u)"
echo "Kernel: $(uname -r)"

# ---------------------------------------------------------------------------
# Step 1: Detect paths
# ---------------------------------------------------------------------------
echo "Server code: $SCRIPT_DIR"
echo "App directory: $APP_DIR"

# Persistent directories — all inside WSL ext4 for speed and self-containment
VENV_DIR="$OPT_DIR/venv"
OVERRIDES_DIR="$OPT_DIR/overrides"
REPOS_DIR="$OPT_DIR/repos"
MODELS_DIR="$OPT_DIR/data"

# Windows-side directories (via /mnt/) — user-facing only
VOICES_DIR="$APP_DIR/voices"
OUTPUT_DIR="$APP_DIR/output"
PROJECTS_DIR="$APP_DIR/projects_output"

mkdir -p "$OPT_DIR" "$OVERRIDES_DIR" "$REPOS_DIR" "$MODELS_DIR"

# Write config for the Python server to read (atomic: write tmp then mv)
_env_tmp="$OPT_DIR/env.conf.tmp.$$"
quote_env_value() {
    local v="$1"
    v="${v//\\/\\\\}"
    v="${v//\"/\\\"}"
    v="${v//\$/\\$}"
    v="${v//\`/\\\`}"
    printf '"%s"' "$v"
}
{
    printf 'APP_DIR=%s\n' "$(quote_env_value "$APP_DIR")"
    printf 'MODELS_DIR=%s\n' "$(quote_env_value "$MODELS_DIR")"
    printf 'VOICES_DIR=%s\n' "$(quote_env_value "$VOICES_DIR")"
    printf 'OUTPUT_DIR=%s\n' "$(quote_env_value "$OUTPUT_DIR")"
    printf 'PROJECTS_DIR=%s\n' "$(quote_env_value "$PROJECTS_DIR")"
    printf 'CACHE_DIR=%s\n' "$(quote_env_value "$CACHE_DIR")"
    printf 'TMPDIR=%s\n' "$(quote_env_value "$TMPDIR")"
    printf 'RUN_DIR=%s\n' "$(quote_env_value "$RUN_DIR")"
    printf 'SECRETS_DIR=%s\n' "$(quote_env_value "$SECRETS_DIR")"
    printf 'DISCOVERY_DIR=%s\n' "$(quote_env_value "$DISCOVERY_DIR")"
    printf 'HF_TOKEN_FILE=%s\n' "$(quote_env_value "$SECRETS_DIR/hf_token")"
    printf 'VENV_DIR=%s\n' "$(quote_env_value "$VENV_DIR")"
    printf 'OVERRIDES_DIR=%s\n' "$(quote_env_value "$OVERRIDES_DIR")"
    printf 'REPOS_DIR=%s\n' "$(quote_env_value "$REPOS_DIR")"
} > "$_env_tmp"
mv -f "$_env_tmp" "$OPT_DIR/env.conf"

echo "Environment config written to $OPT_DIR/env.conf"

# Symlink server code
ln -sfn "$SCRIPT_DIR" "$OPT_DIR/server"
echo "Symlinked server code: $OPT_DIR/server -> $SCRIPT_DIR"

SETUP_READY_STAMP="$RUN_DIR/setup_complete.stamp"
if [ "${TTS_FAST_START:-1}" = "1" ] \
   && [ -f "$SETUP_READY_STAMP" ] \
   && [ -x "$VENV_DIR/bin/python3" ] \
   && [ -f "$OPT_DIR/server/tts_api_server.py" ]; then
    echo "Fast start: setup already completed; server link refreshed."
    exit 0
fi

# ---------------------------------------------------------------------------
# Step 2: Install system dependencies (idempotent)
# ---------------------------------------------------------------------------
echo ""
echo "=== Installing system dependencies ==="

APT_UPDATED=false

install_if_missing() {
    local cmd="$1"
    local pkg="$2"
    if ! command -v "$cmd" > /dev/null 2>&1; then
        if [ "$APT_UPDATED" = false ]; then
            echo "Running apt-get update..."
            apt-get update -qq
            APT_UPDATED=true
        fi
        echo "Installing $pkg..."
        apt-get install -y -qq "$pkg"
    else
        echo "$cmd: already installed"
    fi
}

# Core tools
install_if_missing "ffmpeg" "ffmpeg"
install_if_missing "espeak-ng" "espeak-ng"
install_if_missing "sox" "sox"
install_if_missing "git" "git"

# Libraries needed by Python packages
for pkg in libsndfile1 libsndfile1-dev portaudio19-dev rubberband-cli python3-venv python3-dev build-essential; do
    if ! dpkg -s "$pkg" > /dev/null 2>&1; then
        if [ "$APT_UPDATED" = false ]; then
            echo "Running apt-get update..."
            apt-get update -qq
            APT_UPDATED=true
        fi
        echo "Installing $pkg..."
        apt-get install -y -qq "$pkg"
    else
        echo "$pkg: already installed"
    fi
done

# Check CUDA / GPU availability
echo ""
echo "=== Checking GPU ==="
if command -v nvidia-smi > /dev/null 2>&1; then
    nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>/dev/null || true
    echo "CUDA GPU detected — models will use GPU acceleration"
    CUDA_AVAILABLE=true
else
    echo "WARNING: nvidia-smi not found. Models will run on CPU only."
    echo "For GPU support, install NVIDIA drivers for WSL2:"
    echo "  https://developer.nvidia.com/cuda/wsl"
    CUDA_AVAILABLE=false
fi

# ---------------------------------------------------------------------------
# Step 3: Create base virtual environment (skip if exists and working)
# ---------------------------------------------------------------------------
echo ""
echo "=== Setting up Python virtual environment ==="

base_venv_ready() {
    [ -x "$VENV_DIR/bin/python3" ] || return 1
    "$VENV_DIR/bin/python3" - <<'PY' >/dev/null 2>&1
import importlib.util
required = [
    "torch", "fastapi", "uvicorn", "pydantic", "httpx",
    "numpy", "scipy", "librosa", "soundfile", "huggingface_hub",
]
missing = [m for m in required if importlib.util.find_spec(m) is None]
raise SystemExit(1 if missing else 0)
PY
}

if base_venv_ready; then
    echo "Base venv already has required shared packages — skipping creation"
else
    # Only create venv from scratch if it doesn't exist; otherwise repair in place
    if [ ! -d "$VENV_DIR" ]; then
        echo "Creating virtual environment at $VENV_DIR..."
        python3 -m venv "$VENV_DIR"
        # Verify venv is functional
        if [ ! -x "$VENV_DIR/bin/python3" ] || [ ! -x "$VENV_DIR/bin/pip" ]; then
            echo "ERROR: venv creation produced broken environment, removing and retrying"
            rm -rf "$VENV_DIR"
            python3 -m venv "$VENV_DIR"
        fi
    else
        echo "Venv exists but required imports failed — repairing in place..."
    fi

    # Keep pkg_resources available for older optional model runtimes.
    "$VENV_DIR/bin/pip" install --upgrade pip "setuptools<81" wheel -q

    # PyTorch — install or reinstall
    if ! "$VENV_DIR/bin/python3" -c "import torch" 2>/dev/null; then
        echo ""
        echo "Installing PyTorch (this may take several minutes)..."
        if [ "$CUDA_AVAILABLE" = true ]; then
            "$VENV_DIR/bin/pip" install "torch>=2.2,<2.8" "torchaudio>=2.2,<2.8" \
                --index-url https://download.pytorch.org/whl/cu121
        else
            "$VENV_DIR/bin/pip" install "torch>=2.2,<2.8" "torchaudio>=2.2,<2.8" \
                --index-url https://download.pytorch.org/whl/cpu
        fi
        # Verify installation succeeded
        if ! "$VENV_DIR/bin/python3" -c "import torch; print(f'PyTorch {torch.__version__} OK')"; then
            echo "ERROR: PyTorch installation failed — cannot continue"
            exit 1
        fi
    fi

    # Core shared dependencies
    # SUPPLY-CHAIN / TODO(maintainer): these use open-ended ranges (and bare
    # names) with no upper bound, lock file, or --require-hashes, so each
    # provision re-resolves whatever is newest on PyPI (drift / tampering risk).
    # Replace with exact == pins (and ideally --hash) per Python/CUDA target once
    # a known-good set has been chosen & tested offline. Do NOT add speculative
    # upper bounds here — unverified caps can break resolution.
    echo ""
    echo "Installing shared Python packages..."
    "$VENV_DIR/bin/pip" install -q \
        "transformers>=4.40" \
        "accelerate>=0.26" \
        "scipy>=1.12" \
        "numpy>=1.24" \
        "librosa>=0.10" \
        "soundfile>=0.12" \
        "huggingface_hub[hf_xet]>=0.23" \
        hf_xet \
        httpx \
        "fastapi>=0.110" \
        "uvicorn>=0.29" \
        python-multipart \
        "pydantic>=2.0" \
        requests \
        tqdm

    # Audio processing packages
    echo "Installing audio processing packages..."
    "$VENV_DIR/bin/pip" install -q \
        noisereduce \
        pyloudnorm \
        pydub \
        pyrubberband

    # Whisper dependencies (no torch — uses the shared one)
    echo "Installing Whisper dependencies..."
    "$VENV_DIR/bin/pip" install -q \
        tiktoken \
        more-itertools \
        regex \
        numba
    "$VENV_DIR/bin/pip" install -q "openai-whisper>=20231117,<20260101" --no-deps

    echo "Base venv setup complete!"
fi

# Verify PyTorch (non-fatal — don't let a print error kill setup)
echo ""
echo "=== Verifying installation ==="
"$VENV_DIR/bin/python3" -c "
import torch
print(f'PyTorch: {torch.__version__}')
print(f'CUDA available: {torch.cuda.is_available()}')
if torch.cuda.is_available():
    print(f'GPU: {torch.cuda.get_device_name(0)}')
    print(f'VRAM: {torch.cuda.get_device_properties(0).total_memory / 1024**3:.1f} GB')
" || echo "WARNING: Verification had errors (non-fatal)"

# Create user-facing directories on Windows side; cache/models stay in WSL ext4
mkdir -p "$VOICES_DIR" "$OUTPUT_DIR" "$OUTPUT_DIR/jobs" "$OUTPUT_DIR/logs" \
         "$RUN_DIR" "$SECRETS_DIR" "$PROJECTS_DIR"

# Installer downloads are not runtime assets.  Do not leave several gigabytes
# of reusable pip wheels or abandoned scratch files sitting in the portable
# VHDX after a successful provision.  Model/HuggingFace data is intentionally
# untouched because those files are runtime state.
echo "Clearing completed setup download caches..."
"$VENV_DIR/bin/pip" cache purge >/dev/null 2>&1 || true
find "$TMPDIR" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} + 2>/dev/null || true

echo ""
echo "============================================"
echo "  Setup complete!"
echo "  Models will install on first use."
echo "============================================"
date -u +"%Y-%m-%dT%H:%M:%SZ" > "$SETUP_READY_STAMP"
