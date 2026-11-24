"""Agent Rocko-owned configuration for the transferred TTS engine.

Donor distro, VHDX, public-port, venv, and override-environment assumptions
are intentionally replaced by AR-owned runtime and storage policy.
"""

import os
import sys
import tempfile
from pathlib import Path

from agent_rocko.tts_engine_registry import ENGINE_IDS, engine_table

# ---------------------------------------------------------------------------
# AR-owned paths
# ---------------------------------------------------------------------------
def _owned_path(variable: str, default: str) -> Path:
    return Path(os.environ.get(variable, default)).expanduser().resolve(strict=False)


BASE_DIR = Path(__file__).parent.resolve()
ENGINE_ROOT = BASE_DIR.parent
EXPECTED_WSL_DISTRO = os.environ.get("AR_DISTRO_NAME", "linbox-Agent_Rocko")
AR_SOURCE_ROOT = _owned_path(
    "AR_INSTALLED_SOURCE", "/usr/local/share/agent-rocko/source"
)
AR_STATE_ROOT = _owned_path("AR_STATE_ROOT", "/var/lib/agent-rocko")
AR_CACHE_ROOT = _owned_path("AR_CACHE_ROOT", "/var/cache/agent-rocko")
AR_RUN_ROOT = _owned_path("AR_RUN_ROOT", "/run/agent-rocko")
AR_LOG_ROOT = _owned_path("AR_LOG_ROOT", "/var/log/agent-rocko")
LINUX_STATE_ROOT = AR_STATE_ROOT

# Directories live inside the single AR Linux filesystem.
# Compatibility names below are retained for reviewed donor modules. VENV_DIR
# is the direct AR interpreter prefix, not a virtual environment.
VENV_DIR = Path(sys.prefix).resolve()
PYTHON_PATH = Path(sys.executable).resolve()
OVERRIDES_DIR = AR_STATE_ROOT / "managed" / "tts" / "optional-code"
REPOS_DIR = AR_STATE_ROOT / "managed" / "tts" / "source"
MODELS_DIR = _owned_path(
    "TTS_SERVER_MODELS_DIR", str(AR_STATE_ROOT / "models" / "tts")
)
COMPONENT_PACK_VIEW_ROOT = AR_STATE_ROOT / "component-pack-views" / "components"
CACHE_DIR = AR_CACHE_ROOT / "tts"

# TTS artifacts and content are AR-owned Linux state served through AR APIs.
_app_dir = str(ENGINE_ROOT)
APP_DIR = ENGINE_ROOT
OUTPUT_DIR = AR_STATE_ROOT / "artifacts" / "tts"
# Note: env.conf uses VOICES_DIR (plural), Python var is VOICE_DIR (singular)
VOICE_DIR = AR_STATE_ROOT / "content" / "tts" / "voices"
PROJECTS_OUTPUT = AR_STATE_ROOT / "projects" / "tts"
# Derive from the resolved OUTPUT_DIR (not raw _app_dir) so a single OUTPUT_DIR
# override propagates here, matching how JOBS_DIR/WORKER_LOG_DIR are built.
RUN_DIR = AR_RUN_ROOT / "engines" / "tts"
SECRETS_DIR = AR_STATE_ROOT / "secrets" / "tts"
DISCOVERY_DIR = AR_RUN_ROOT / "internal-registry" / "tts"
APP_HOME_DIR = CACHE_DIR / "home"
XDG_CACHE_DIR = CACHE_DIR / "xdg-cache"
XDG_DATA_DIR = CACHE_DIR / "xdg-data"
XDG_CONFIG_DIR = CACHE_DIR / "xdg-config"
XDG_STATE_DIR = CACHE_DIR / "xdg-state"
TMP_DIR = CACHE_DIR / "tmp"
PIP_CACHE_DIR = CACHE_DIR / "pip"
NUMBA_CACHE_DIR = CACHE_DIR / "numba"
TRITON_CACHE_DIR = CACHE_DIR / "triton"
CUDA_CACHE_DIR = CACHE_DIR / "cuda"
TORCHINDUCTOR_CACHE_DIR = CACHE_DIR / "torchinductor"
MPLCONFIG_DIR = CACHE_DIR / "matplotlib"

# Never inherit WSL's Windows-appended PATH. If a required Linux dependency is
# missing, fail diagnostics clearly instead of silently running a tool from C:
# or an unrelated Linbox app. /usr/lib/wsl/lib contains nvidia-smi in WSL2.
PORTABLE_EXEC_PATH = ":".join((
    str(PYTHON_PATH.parent),
    "/usr/local/cuda/bin",
    "/usr/lib/wsl/lib",
    "/usr/local/sbin",
    "/usr/local/bin",
    "/usr/sbin",
    "/usr/bin",
    "/sbin",
    "/bin",
))

# HuggingFace token storage
HF_TOKEN_FILE = SECRETS_DIR / "hf_token"
LEGACY_HF_TOKEN_FILE = HF_TOKEN_FILE


def _is_wsl_runtime() -> bool:
    """Return True only inside WSL; native development imports remain usable."""
    if sys.platform != "linux":
        return False
    try:
        return "microsoft" in Path("/proc/version").read_text(encoding="utf-8").lower()
    except (OSError, UnicodeDecodeError):
        return False


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(root.resolve(strict=False))
        return True
    except (OSError, ValueError):
        return False


def validate_runtime_location() -> None:
    """Fail closed if this engine is launched outside the AR Linux distro."""
    if not _is_wsl_runtime():
        return

    errors: list[str] = []
    actual_distro = os.environ.get("WSL_DISTRO_NAME", "")
    if actual_distro != EXPECTED_WSL_DISTRO:
        errors.append(
            f"expected WSL distro {EXPECTED_WSL_DISTRO!r}, got "
            f"{actual_distro or 'unknown'!r}"
        )

    if not _is_within(BASE_DIR, AR_SOURCE_ROOT):
        errors.append(f"engine source escapes {AR_SOURCE_ROOT}: {BASE_DIR}")

    state_paths = {
        "BASE_DIR": BASE_DIR,
        "OVERRIDES_DIR": OVERRIDES_DIR,
        "REPOS_DIR": REPOS_DIR,
        "MODELS_DIR": MODELS_DIR,
        "OUTPUT_DIR": OUTPUT_DIR,
        "VOICE_DIR": VOICE_DIR,
        "PROJECTS_OUTPUT": PROJECTS_OUTPUT,
        "SECRETS_DIR": SECRETS_DIR,
        "HF_TOKEN_FILE": HF_TOKEN_FILE,
    }
    for name, path in state_paths.items():
        expected_root = AR_SOURCE_ROOT if name == "BASE_DIR" else AR_STATE_ROOT
        if not _is_within(path, expected_root):
            errors.append(f"{name} escapes {expected_root}: {path}")

    for name, path, root in (
        ("CACHE_DIR", CACHE_DIR, AR_CACHE_ROOT),
        ("TMP_DIR", TMP_DIR, AR_CACHE_ROOT),
        ("RUN_DIR", RUN_DIR, AR_RUN_ROOT),
        ("DISCOVERY_DIR", DISCOVERY_DIR, AR_RUN_ROOT),
    ):
        if not _is_within(path, root):
            errors.append(f"{name} escapes {root}: {path}")

    if PYTHON_PATH != Path(sys.executable).resolve():
        errors.append(f"TTS engine must use the active AR Python: {PYTHON_PATH}")
    if sys.prefix != sys.base_prefix:
        errors.append("TTS engine refuses virtual-environment execution")

    if errors:
        raise RuntimeError("Unsafe Agent Rocko TTS launch refused: " + "; ".join(errors))


def app_environment() -> dict[str, str]:
    """Return environment variables that keep runtime state AR-owned."""
    from agent_rocko.host_resource_pressure import windows_host_observer_environment
    return {
        **windows_host_observer_environment(),
        "HOME": str(APP_HOME_DIR),
        "XDG_CACHE_HOME": str(XDG_CACHE_DIR),
        "XDG_DATA_HOME": str(XDG_DATA_DIR),
        "XDG_CONFIG_HOME": str(XDG_CONFIG_DIR),
        "XDG_STATE_HOME": str(XDG_STATE_DIR),
        "PATH": PORTABLE_EXEC_PATH,
        "PYTHONNOUSERSITE": "1",
        "PIP_CACHE_DIR": str(PIP_CACHE_DIR),
        "NUMBA_CACHE_DIR": str(NUMBA_CACHE_DIR),
        "TRITON_CACHE_DIR": str(TRITON_CACHE_DIR),
        "CUDA_CACHE_PATH": str(CUDA_CACHE_DIR),
        "TORCHINDUCTOR_CACHE_DIR": str(TORCHINDUCTOR_CACHE_DIR),
        "MPLCONFIGDIR": str(MPLCONFIG_DIR),
        "HF_HOME": str(MODELS_DIR),
        "HF_HUB_CACHE": str(MODELS_DIR / "hub"),
        "HUGGINGFACE_HUB_CACHE": str(MODELS_DIR / "hub"),
        "HF_HUB_DISABLE_XET": os.environ.get("HF_HUB_DISABLE_XET", "1"),
        # Inference is never an acquisition path.  Qualified optional-component
        # installation owns model/package downloads and verifies them before
        # recording installed state.  These flags cover Hugging Face clients
        # used indirectly by Transformers, Diffusers, and model libraries.
        # They intentionally do not block Edge TTS's separately authorized
        # HTTPS service calls.
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "HF_DATASETS_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "DO_NOT_TRACK": "1",
        "HF_DATASETS_CACHE": str(MODELS_DIR / "datasets"),
        "HF_MODULES_CACHE": str(MODELS_DIR / "modules"),
        "TRANSFORMERS_CACHE": str(MODELS_DIR / "hub"),
        "TORCH_HOME": str(MODELS_DIR / "torch"),
        "COQUI_TTS_CACHE": str(MODELS_DIR / "coqui"),
        "TTS_HOME": str(MODELS_DIR / "coqui"),
        "COQUI_TOS_AGREED": "1",
        "TMPDIR": str(TMP_DIR),
        "TTS_SERVER_APP_DIR": str(ENGINE_ROOT),
        "TTS_SERVER_MODELS_DIR": str(MODELS_DIR),
        "TTS_SERVER_RUN_DIR": str(RUN_DIR),
        "APPHUB_REGISTRY_DIR": str(DISCOVERY_DIR),
    }


def setup_environment():
    """Configure environment variables for HuggingFace, CUDA, tempfile, etc."""
    validate_runtime_location()
    for path in (
        APP_HOME_DIR, XDG_CACHE_DIR, XDG_DATA_DIR, XDG_CONFIG_DIR,
        XDG_STATE_DIR, RUN_DIR, SECRETS_DIR, DISCOVERY_DIR, TMP_DIR,
        PIP_CACHE_DIR, NUMBA_CACHE_DIR, TRITON_CACHE_DIR, CUDA_CACHE_DIR,
        TORCHINDUCTOR_CACHE_DIR, MPLCONFIG_DIR,
        OUTPUT_DIR, VOICE_DIR, PROJECTS_OUTPUT, REPOS_DIR, OVERRIDES_DIR,
        WORKER_LOG_DIR,
        MODELS_DIR / "hub", MODELS_DIR / "datasets",
        MODELS_DIR / "modules", MODELS_DIR / "torch", MODELS_DIR / "coqui",
    ):
        path.mkdir(parents=True, exist_ok=True)

    try:
        SECRETS_DIR.chmod(0o700)
    except OSError:
        pass

    os.environ.update(app_environment())

    # Re-bind Python's tempfile module to the app-owned tmp dir. Just setting
    # TMPDIR isn't enough — the tempfile module caches its choice on first use.
    tempfile.tempdir = str(TMP_DIR)

    # Unbuffered output for real-time log streaming
    os.environ["PYTHONUNBUFFERED"] = "1"


# ---------------------------------------------------------------------------
# App metadata
# ---------------------------------------------------------------------------

# API Server settings
# Bind to loopback by default — this is a single-user local desktop app and the
# The private API is always loopback-bound and protected by an engine token.
DEFAULT_API_HOST = "127.0.0.1"
DEFAULT_API_PORT = int(os.environ.get("AR_TTS_INTERNAL_PORT", "18190"))
DEFAULT_BRIDGE_PORT = int(os.environ.get("AR_PORT", "10190"))

# Job management
JOBS_DIR = OUTPUT_DIR / "jobs"
MAX_RETRIES = 3
MAX_JOB_AGE_HOURS = 72

# Whisper verification
WHISPER_MODEL_SIZE = "base"
WHISPER_ENABLED = True
WHISPER_DEFAULT_TOLERANCE = 80.0
from agent_rocko.asr_choices import ASR_CHOICES

WHISPER_AVAILABLE_MODELS = {
    model: {key: profile[key] for key in ("params", "vram", "speed", "note")}
    for model, profile in ASR_CHOICES.items()
}

# Server — max concurrent pipeline threads.
# Each thread holds for an entire job (all chunks + post-processing).
# Since threads are I/O-bound (blocking on worker HTTP), set this high enough
# that loaded models don't block each other.  One per model is the minimum;
# two per model allows overlapping jobs for the same model.
MAX_INFERENCE_WORKERS = 16

# Worker management
WORKER_PORT_MIN = int(os.environ.get("AR_TTS_WORKER_PORT_MIN", "19100"))
WORKER_PORT_MAX = int(os.environ.get("AR_TTS_WORKER_PORT_MAX", "19999"))
WORKER_HEALTH_INTERVAL = 10
WORKER_STARTUP_TIMEOUT = 120
WORKER_MAX_HEALTH_FAILURES = 3
WORKER_AUTO_SPAWN = True
WORKER_LOG_DIR = AR_LOG_ROOT / "engines" / "tts" / "workers"
# Auto-detect: default to cuda:0 if GPU available, else cpu.
# Deferred to first access to avoid blocking module import with subprocess.
_worker_default_device: str | None = None

def _detect_default_device() -> str:
    global _worker_default_device
    if _worker_default_device is not None:
        return _worker_default_device
    try:
        import subprocess
        r = subprocess.run(["nvidia-smi"], capture_output=True, timeout=5)
        if r.returncode == 0:
            _worker_default_device = "cuda:0"
            return _worker_default_device
    except Exception:
        pass
    _worker_default_device = "cpu"
    return _worker_default_device

class _LazyDevice(str):
    """String subclass that defers nvidia-smi detection to first access."""
    def __new__(cls):
        return str.__new__(cls, "")
    def __str__(self):
        return _detect_default_device()
    def __repr__(self):
        return repr(_detect_default_device())
    def __eq__(self, other):
        return _detect_default_device() == other
    def __ne__(self, other):
        return _detect_default_device() != other
    def __hash__(self):
        return hash(_detect_default_device())
    def __bool__(self):
        return bool(_detect_default_device())
    def startswith(self, prefix, *args):
        return _detect_default_device().startswith(prefix, *args)
    def split(self, *args, **kwargs):
        return _detect_default_device().split(*args, **kwargs)
    def __contains__(self, item):
        return item in _detect_default_device()
    def __add__(self, other):
        return _detect_default_device() + other
    def __radd__(self, other):
        return other + _detect_default_device()
    def format(self, *args, **kwargs):
        return _detect_default_device().format(*args, **kwargs)
    def __format__(self, format_spec):
        return format(_detect_default_device(), format_spec)
    # Common str transforms that would otherwise operate on the empty backing
    # string and silently mis-detect the device. (Note: json.dumps and other C
    # consumers read the str subclass's underlying buffer directly and cannot be
    # intercepted here — callers serializing this value must wrap it in str().)
    def lower(self, *args, **kwargs):
        return _detect_default_device().lower(*args, **kwargs)
    def upper(self, *args, **kwargs):
        return _detect_default_device().upper(*args, **kwargs)
    def replace(self, *args, **kwargs):
        return _detect_default_device().replace(*args, **kwargs)
    def strip(self, *args, **kwargs):
        return _detect_default_device().strip(*args, **kwargs)
    def lstrip(self, *args, **kwargs):
        return _detect_default_device().lstrip(*args, **kwargs)
    def rstrip(self, *args, **kwargs):
        return _detect_default_device().rstrip(*args, **kwargs)
    def encode(self, *args, **kwargs):
        return _detect_default_device().encode(*args, **kwargs)
    def __getitem__(self, key):
        return _detect_default_device()[key]
    def __len__(self):
        return len(_detect_default_device())
    def __iter__(self):
        return iter(_detect_default_device())

WORKER_DEFAULT_DEVICE = _LazyDevice()

# Per-model inference timeouts (seconds)
MODEL_INFER_TIMEOUT = engine_table("infer_timeout_sec", synthesis_only=True)
DEFAULT_INFER_TIMEOUT = 300.0

# ---------------------------------------------------------------------------
# Model -> override mapping
# AR forbids model-specific Python override environments; all values stay None.
# ---------------------------------------------------------------------------
MODEL_OVERRIDE_MAP = {model: None for model in ENGINE_IDS}

# ---------------------------------------------------------------------------
# Model metadata (for UI display and installation)
# ---------------------------------------------------------------------------
MODEL_SETUP = engine_table("setup")

# Conservative planning estimates for external orchestrators. These are not
# hard CUDA limits: generation length, precision, attention backend, and voice
# cloning inputs can add transient allocations. Callers should compare these
# values with live /api/devices free VRAM and keep a safety reserve.
MODEL_VRAM_ESTIMATE_GB = engine_table("vram_gb")

# Per-model recommended defaults
MODEL_DEFAULTS = engine_table("defaults", synthesis_only=True)

# Non-slider model-native controls exposed by the Testing tab.
# Word, chunk, and max-token controls stay hidden because the app owns
# chunking and text sizing.
MODEL_FIELDS = engine_table("ui_fields")

# Spinbox/slider config: param -> (label, min, max, step, format)
PARAM_CONFIG = {
    "temperature":          ("Temperature",  0.0,  3.0,  0.05, ".2f"),
    "speed":                ("Speed",        0.5,  2.0,  0.1,  ".1f"),
    "repetition_penalty":   ("Repetition Penalty", 0.5, 5.0, 0.1, ".1f"),
    "top_p":                ("Top P",        0.0,  1.0,  0.05, ".2f"),
    "top_k":                ("Top K",        1,    200,  1,    "d"),
    "cfg_scale":            ("CFG Scale",    0.0,  10.0, 0.5,  ".1f"),
    "exaggeration":         ("Exaggeration", 0.0,  1.0,  0.05, ".2f"),
    "cfg_weight":           ("CFG Weight",   0.0,  1.0,  0.05, ".2f"),
    "waveform_temperature": ("Waveform Temperature", 0.0, 3.0, 0.05, ".2f"),
    "seed":                 ("Seed",         0,    99999,1,    "d"),
    "nfe_step":             ("NFE Steps",    4,    64,   4,    "d"),
    "pitch":                ("Pitch Hz",    -50,   50,   5,    "d"),
    "volume":               ("Volume %",    -50,   50,   5,    "d"),
    "cfg_alpha":            ("CFG Alpha",    0.5,  3.0,  0.1,  ".1f"),
    "de_reverb":            ("De-reverb",    0.0,  1.0,  0.1,  ".1f"),
    "de_ess":               ("De-ess",       0.0,  1.0,  0.1,  ".1f"),
    "tolerance":            ("Tolerance",    0,    100,  5,    "d"),
}

# Per-model PARAM_CONFIG overrides — narrow ranges where a model rejects values
# that the global slider allows. Format: {model: {param: (min, max, step)}}.
# Only the fields you supply are overridden; others fall through to PARAM_CONFIG.
PARAM_OVERRIDES = engine_table("param_overrides")

TOOLTIPS = {
    "speed": "Playback speed multiplier. 1.0 = normal, 0.5 = half, 2.0 = double. Pitch-preserving time-stretch via pyrubberband.",
    "temperature": "Controls randomness. Lower = consistent, Higher = expressive.",
    "repetition_penalty": "Penalizes repeated words/sounds. Higher = less repetition.",
    "de_reverb": "Remove room echo. 0.0 = none, 1.0 = maximum.",
    "de_ess": "Reduce harsh sibilance. 0.0 = none, 1.0 = maximum.",
    "format": "Output audio format. WAV = lossless, MP3 = compressed.",
    "top_p": "Nucleus sampling — probability threshold for token selection.",
    "top_k": "Limits token selection to top K most likely options.",
    "cfg_scale": "Classifier-Free Guidance. Higher = follows text more closely.",
    "exaggeration": "Emotional intensity (Chatterbox only). 0 = neutral, 1 = max.",
    "cfg_weight": "CFG weight for Chatterbox voice matching.",
    "waveform_temperature": "Controls waveform variation in Bark.",
    "seed": "Random seed for reproducibility. 0 = random each time.",
    "nfe_step": "Diffusion/flow integration steps. VoxCPM2 defaults to 10; F5-TTS defaults to 32. Higher can improve quality but increases runtime.",
    "pitch": "Pitch adjustment in Hz for Edge-TTS voices. 0 = normal, +10 = higher, -10 = lower.",
    "volume": "Volume adjustment percentage for Edge-TTS voices. 0 = normal, +20 = louder, -20 = softer.",
    "language": "XTTS synthesis language. Pick the language that matches the input text.",
    "voice_description": "Parler voice/style prompt. Describe speaker identity, recording quality, pace, emotion, and tone.",
    "cfg_alpha": "Voxtral flow-matching guidance. Higher = stricter voice match, lower = more variation. 1.2 default.",
}
