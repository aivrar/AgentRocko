#!/usr/bin/env bash
set -Eeuo pipefail

if [[ "$(id -u)" -ne 0 ]]; then
  exec sudo -n --preserve-env=AR_SOURCE bash "$0" "$@"
fi

# The native launcher invokes setup without AR_SOURCE on every launch. Once a
# guardian-bound installation exists, that path only verifies it. An explicit
# AR_SOURCE (or disposable image build) retains the full installation behavior.
AR_VERIFY_EXISTING=0
if [[ -z "${AR_SOURCE+x}" && "${AR_IMAGE_BUILD:-0}" != "1" && \
      -f /etc/agent-rocko-build-id ]]; then
  AR_VERIFY_EXISTING=1
fi
AR_SOURCE="${AR_SOURCE:-/opt/app}"
AR_INSTALLED_SOURCE="/usr/local/share/agent-rocko/source"
AR_STATE_ROOT="/var/lib/agent-rocko"
if [[ -e "$AR_STATE_ROOT/application-updates/pending.json" || -e "$AR_STATE_ROOT/model-storage-migration.json" || -e "$AR_STATE_ROOT/runtime-storage-migration.json" ]]; then
  echo "An interrupted application update or storage migration requires recovery before AR can start." >&2
  exit 7
fi
AR_LOG_ROOT="/var/log/agent-rocko"
AR_PYTHON_VERSION="${AR_PYTHON_VERSION:-3.14.7}"
AR_PYTHON="/usr/local/bin/python3.14"
AR_PYTHON_GROUPS="${AR_PYTHON_GROUPS:-}"
AR_IMAGE_BUILD="${AR_IMAGE_BUILD:-0}"
AR_ROOTFS_COMPONENT_BUILD_REQUEST="${AR_ROOTFS_COMPONENT_BUILD_REQUEST:-}"
AR_SOURCE_REFRESH="${AR_SOURCE_REFRESH:-0}"
AR_REUSE_QUALIFIED_PYTHON="${AR_REUSE_QUALIFIED_PYTHON:-0}"
if [[ "$AR_REUSE_QUALIFIED_PYTHON" != "0" && "$AR_REUSE_QUALIFIED_PYTHON" != "1" ]]; then
  echo "AR_REUSE_QUALIFIED_PYTHON must be 0 or 1" >&2
  exit 7
fi
if [[ "$AR_REUSE_QUALIFIED_PYTHON" == "1" ]] && \
   [[ "$AR_IMAGE_BUILD" != "1" || "$AR_SOURCE_REFRESH" != "0" || -z "$AR_ROOTFS_COMPONENT_BUILD_REQUEST" ]]; then
  echo "Qualified Python reuse requires a disposable, exact-request image build" >&2
  exit 7
fi
if [[ "$AR_SOURCE_REFRESH" != "0" && "$AR_SOURCE_REFRESH" != "1" ]]; then
  echo "AR_SOURCE_REFRESH must be 0 or 1" >&2
  exit 7
fi
if [[ "$AR_SOURCE_REFRESH" == "1" ]] && \
   [[ "$AR_IMAGE_BUILD" == "1" || -n "$AR_PYTHON_GROUPS" || -n "$AR_ROOTFS_COMPONENT_BUILD_REQUEST" ]]; then
  echo "Source refresh cannot build or change dependency groups" >&2
  exit 7
fi
AR_PYTHON_SOURCE_SHA256="3b48dac8fb59f62eaa67ac83c1eb12bda1b7a08406dd286e252c11a66be27f81"
AR_FFMPEG_PACKAGE_VERSION="7:6.1.1-3ubuntu5"
AR_FFMPEG_SHA256="ed16af623947494a72e284b6eb8ff225f2da22b38b5d5069c2fd4b4ba3384e41"
AR_FFPROBE_SHA256="272f6ebc634a63d9c8b4ca68e964119d980f25154e5aa2c35e5487da48e9a58f"
AR_REQUIREMENTS="$AR_INSTALLED_SOURCE/packaging/linux/requirements"
pip_arguments=(
  --break-system-packages
  --disable-pip-version-check
  --no-cache-dir
)
if [[ "$AR_IMAGE_BUILD" != "1" ]]; then
  pip_arguments+=(--no-index)
fi
if [[ "$AR_REUSE_QUALIFIED_PYTHON" == "1" ]]; then
  export PIP_NO_INDEX=1
fi
if [[ "$AR_SOURCE_REFRESH" == "1" ]]; then
  pip_arguments+=(--no-deps)
fi

if [[ "$AR_VERIFY_EXISTING" != "1" ]] && \
   [[ ! -f "$AR_SOURCE/pyproject.toml" || ! -d "$AR_SOURCE/src/agent_rocko" || \
      ! -f "$AR_SOURCE/engines/tts_server/server/tts_api_server.py" || \
      ! -f "$AR_SOURCE/native/windows_guardian/src/main.rs" ]]; then
  echo "Agent Rocko source package is incomplete at $AR_SOURCE" >&2
  exit 2
fi

if [[ "$AR_SOURCE_REFRESH" == "1" ]]; then
  "$AR_PYTHON" -I -B "$AR_SOURCE/packaging/linux/verify_source_refresh.py" \
    --stage "$AR_SOURCE" --phase dependencies
elif [[ "$AR_REUSE_QUALIFIED_PYTHON" == "1" ]]; then
  "$AR_PYTHON" -I -B "$AR_SOURCE/packaging/linux/verify_everyday_python.py" \
    "$AR_SOURCE/packaging/linux/requirements/qualified-everyday-cp314.lock"
fi

runtime_packages=(
  bubblewrap
  ca-certificates
  espeak-ng
  ffmpeg
  fluidsynth
  fonts-dejavu-core
  gcc
  git
  libasound2t64
  libbz2-1.0
  libc6-dev
  libcairo2
  libdb5.3t64
  libegl1
  libexif12
  libexpat1
  libffi8
  libfluidsynth3
  libfontconfig1
  libgdbm6t64
  libgl1
  libglu1-mesa
  liblzma5
  libncursesw6
  libreadline8t64
  libsndfile1
  libportaudio2
  libsqlite3-0
  libssl3t64
  libwayland-client0
  libxkbcommon0
  libxrender1
  libzstd1
  mesa-vulkan-drivers
  rubberband-cli
  sox
  tk8.6
  util-linux
  # Chromium headless shell (browser control): in every base since baby step 8, step 5.
  libatk-bridge2.0-0t64
  libatk1.0-0t64
  libatspi2.0-0t64
  libnspr4
  libnss3
  libxcomposite1
  libxdamage1
)

build_packages=(
  build-essential
  curl
  libbluetooth-dev
  libbz2-dev
  libdb-dev
  libexpat1-dev
  libffi-dev
  libgdbm-dev
  liblzma-dev
  libncurses-dev
  libreadline-dev
  libsqlite3-dev
  libssl-dev
  libzstd-dev
  pkg-config
  tk-dev
  uuid-dev
  xz-utils
  zlib1g-dev
)

if [[ "$AR_PYTHON_VERSION" != "3.14.7" ]]; then
  echo "This build recipe is checksum-locked to candidate Python 3.14.7" >&2
  exit 3
fi

python_build_required=0
if [[ ! -x "$AR_PYTHON" ]] || \
   [[ "$($AR_PYTHON -c 'import sys; print(sys.version.split()[0])')" != "$AR_PYTHON_VERSION" ]]; then
  python_build_required=1
fi
if [[ ( "$AR_VERIFY_EXISTING" == "1" || "$AR_SOURCE_REFRESH" == "1" || "$AR_REUSE_QUALIFIED_PYTHON" == "1" ) && "$python_build_required" == "1" ]]; then
  echo "Installed Python differs from the runtime lock; run an explicit qualified installation." >&2
  exit 7
fi

system_packages=("${runtime_packages[@]}")
if [[ "$python_build_required" == "1" ]]; then
  system_packages+=("${build_packages[@]}")
fi

missing_packages=()
for package in "${system_packages[@]}"; do
  if [[ "$package" == "ffmpeg" ]] && \
     [[ "$(dpkg-query -W -f='${Version}' ffmpeg 2>/dev/null || true)" != "$AR_FFMPEG_PACKAGE_VERSION" ]]; then
    missing_packages+=("ffmpeg=$AR_FFMPEG_PACKAGE_VERSION")
  elif ! dpkg-query -W -f='${Status}' "$package" 2>/dev/null | grep -q 'install ok installed'; then
    missing_packages+=("$package")
  fi
done

if (( ${#missing_packages[@]} )); then
  if [[ "$AR_VERIFY_EXISTING" == "1" || "$AR_SOURCE_REFRESH" == "1" || "$AR_REUSE_QUALIFIED_PYTHON" == "1" ]]; then
    echo "Installed system packages differ from the runtime lock; run an explicit qualified installation." >&2
    exit 7
  fi
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install -y --allow-downgrades --no-install-recommends "${missing_packages[@]}"
fi

if [[ "$(dpkg-query -W -f='${Version}' ffmpeg 2>/dev/null || true)" != "$AR_FFMPEG_PACKAGE_VERSION" ]]; then
  echo "FFmpeg package version does not match the qualified runtime lock" >&2
  exit 6
fi
printf '%s  %s\n' "$AR_FFMPEG_SHA256" /usr/bin/ffmpeg | sha256sum --check --strict
printf '%s  %s\n' "$AR_FFPROBE_SHA256" /usr/bin/ffprobe | sha256sum --check --strict

if [[ "$AR_VERIFY_EXISTING" == "1" ]]; then
  if [[ -n "$AR_PYTHON_GROUPS" || -n "$AR_ROOTFS_COMPONENT_BUILD_REQUEST" ]]; then
    echo "Changing installed components requires an explicit AR_SOURCE installation." >&2
    exit 7
  fi
  "$AR_PYTHON" -I -B -m agent_rocko.installed_runtime
  "$AR_PYTHON" -I -B -m pip check
  exit 0
fi

if [[ "$python_build_required" == "1" ]]; then
  python_archive="/tmp/Python-$AR_PYTHON_VERSION.tar.xz"
  python_source="/tmp/Python-$AR_PYTHON_VERSION"
  curl --fail --location --retry 3 \
    "https://www.python.org/ftp/python/$AR_PYTHON_VERSION/Python-$AR_PYTHON_VERSION.tar.xz" \
    --output "$python_archive"
  printf '%s  %s\n' "$AR_PYTHON_SOURCE_SHA256" "$python_archive" | sha256sum --check --strict
  rm -rf -- "$python_source"
  tar -xJf "$python_archive" -C /tmp
  pushd "$python_source" >/dev/null
  build_jobs="$(nproc)"
  if (( build_jobs > 8 )); then
    build_jobs=8
  fi
  ./configure \
    --prefix=/usr/local \
    --enable-optimizations \
    --with-lto \
    --with-ensurepip=install
  make -j"$build_jobs"
  make altinstall
  popd >/dev/null
  rm -rf -- "$python_source" "$python_archive"
fi

ln -sfn "$AR_PYTHON" /usr/local/bin/python3

install -d -m 0755 \
  "$AR_INSTALLED_SOURCE" \
  "$AR_STATE_ROOT" \
  "$AR_LOG_ROOT" \
  /var/cache/agent-rocko \
  /run/agent-rocko
find "$AR_INSTALLED_SOURCE" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +
cp -a "$AR_SOURCE/pyproject.toml" "$AR_INSTALLED_SOURCE/"
cp -a "$AR_SOURCE/src" "$AR_INSTALLED_SOURCE/"
# Baby step 8: installer payloads stay outside the image; the payload home serves them (store, this
# installation's config/product, the address). Their *.json metadata is copied as before.
tar -C "$AR_SOURCE" \
  --exclude='config/product/native-artifacts/*.tar.gz' \
  --exclude='config/product/python-wheels/*.whl' \
  --exclude='config/product/component-pack-assets/*.blob' \
  --exclude='config/product/component-pack-assets/*.npy' \
  -cf - config | tar -C "$AR_INSTALLED_SOURCE" -xpf -
cp -a "$AR_SOURCE/contracts" "$AR_INSTALLED_SOURCE/"
cp -a "$AR_SOURCE/engines" "$AR_INSTALLED_SOURCE/"
cp -a "$AR_SOURCE/packaging" "$AR_INSTALLED_SOURCE/"
cp -a "$AR_SOURCE/native" "$AR_INSTALLED_SOURCE/"

AR_IMMUTABLE_ROOTFS_REQUEST="$AR_INSTALLED_SOURCE/../rootfs-component-build-request.json"
AR_IMMUTABLE_GRAPH_RECEIPT="$AR_INSTALLED_SOURCE/../shared-python-graph-build.json"
if [[ -n "$AR_ROOTFS_COMPONENT_BUILD_REQUEST" ]]; then
  if [[ "$AR_IMAGE_BUILD" != "1" || ! -f "$AR_ROOTFS_COMPONENT_BUILD_REQUEST" || \
        -L "$AR_ROOTFS_COMPONENT_BUILD_REQUEST" ]]; then
    echo "Rootfs component request is restricted to a real disposable image-build input" >&2
    exit 5
  fi
  install -m 0644 "$AR_ROOTFS_COMPONENT_BUILD_REQUEST" "$AR_IMMUTABLE_ROOTFS_REQUEST"
elif [[ "$AR_IMAGE_BUILD" == "1" ]]; then
  rm -f -- "$AR_IMMUTABLE_ROOTFS_REQUEST" "$AR_IMMUTABLE_GRAPH_RECEIPT"
fi

if [[ "$AR_SOURCE_REFRESH" == "1" ]]; then
  "$AR_PYTHON" -c 'import importlib.metadata; assert importlib.metadata.version("setuptools") == "80.9.0"'
else
  "$AR_PYTHON" -m pip install \
    "${pip_arguments[@]}" \
    'setuptools==80.9.0'
fi
"$AR_PYTHON" -m pip install \
  "${pip_arguments[@]}" \
  --no-build-isolation \
  --constraint "$AR_REQUIREMENTS/qualified-core-cp314.lock" \
  "$AR_INSTALLED_SOURCE"
if [[ "$AR_IMAGE_BUILD" == "1" && "$AR_REUSE_QUALIFIED_PYTHON" != "1" ]]; then
  everyday_lock="$AR_REQUIREMENTS/qualified-everyday-cp314.lock"
  "$AR_PYTHON" -I -B -m pip install "${pip_arguments[@]}" --require-hashes \
    --only-binary=:all: --no-deps --requirement "$everyday_lock"
  "$AR_PYTHON" -I -B "$AR_INSTALLED_SOURCE/packaging/linux/verify_everyday_python.py" "$everyday_lock"
fi
"$AR_PYTHON" -m pip check

# UI self-build tests use the pinned interpreter inside the existing Linux
# qualification sandbox. Normal startup never downloads or installs it.
javascript_arguments=()
if [[ "$AR_IMAGE_BUILD" == "1" ]]; then
  javascript_arguments+=(--download)
fi
"$AR_PYTHON" -I -B "$AR_INSTALLED_SOURCE/packaging/linux/install_javascript_runtime.py" \
  "${javascript_arguments[@]}"

if [[ -n "$AR_ROOTFS_COMPONENT_BUILD_REQUEST" ]]; then
  AR_IMAGE_BUILD=1 "$AR_PYTHON" \
    "$AR_INSTALLED_SOURCE/packaging/linux/assemble_shared_python_graph.py" \
    --groups "$AR_PYTHON_GROUPS" \
    --execute \
    --lifecycle-request "$AR_IMMUTABLE_ROOTFS_REQUEST" \
    --report "$AR_IMMUTABLE_GRAPH_RECEIPT"
elif [[ -n "$AR_PYTHON_GROUPS" ]]; then
  AR_IMAGE_BUILD=1 "$AR_PYTHON" \
    "$AR_INSTALLED_SOURCE/packaging/linux/assemble_shared_python_graph.py" \
    --groups "$AR_PYTHON_GROUPS" \
    --execute \
    --report "$AR_IMMUTABLE_GRAPH_RECEIPT"
fi
# Chromium is in every image build (baby step 8, step 5), as the browser group triggered it before.
if [[ "$AR_IMAGE_BUILD" == "1" || ",$AR_PYTHON_GROUPS," == *",python.browser-control,"* ]]; then
  AR_IMAGE_BUILD=1 "$AR_PYTHON" -I -B "$AR_INSTALLED_SOURCE/packaging/linux/install_browser_runtime.py" \
    --source "$AR_INSTALLED_SOURCE/config/product/browser-runtime" \
    --destination /usr/local/share/agent-rocko/browsers
fi

(
  cd /
  env -u PYTHONPATH "$AR_PYTHON" \
    "$AR_INSTALLED_SOURCE/packaging/linux/initialize_state.py" \
    --checkpoint "$AR_STATE_ROOT/repository-slice.json"
)

cat > /etc/agent-rocko-release <<'EOF'
AGENT_ROCKO_DISTRO_ID=agent-rocko
AGENT_ROCKO_RELEASE=0.1.0
AGENT_ROCKO_PYTHON_MODE=direct-ar-owned-cpython-3.14.7
AGENT_ROCKO_DEPENDENCY_LOCK=qualified-core-cp314-20260828
AGENT_ROCKO_PUBLIC_INGRESS=127.0.0.1:10190
EOF

if [[ "$python_build_required" == "1" ]]; then
  apt-get purge -y --auto-remove "${build_packages[@]}"
fi
for package in "${build_packages[@]}"; do
  if dpkg-query -W -f='${Status}' "$package" 2>/dev/null | grep -q 'install ok installed'; then
    echo "Build-only package remained in the final distro: $package" >&2
    exit 4
  fi
done
"$AR_PYTHON" - <<'PY'
import bz2
import ctypes
import curses
import dbm
import lzma
import readline
import sqlite3
import ssl
import tkinter
import uuid
import zlib
from xml.parsers import expat

assert ssl.OPENSSL_VERSION
assert sqlite3.sqlite_version
PY

apt-get clean
rm -rf /var/lib/apt/lists/* /root/.cache/pip

cd /
env -u PYTHONPATH "$AR_PYTHON" - <<'PY'
import agent_rocko
from agent_rocko.product_registry import load_product_manifest
from pathlib import Path

manifest = load_product_manifest()
assert manifest["product"]["service_id"] == "agent_rocko"
assert manifest["product"]["ingress"]["port"] == 10190
module_path = Path(agent_rocko.__file__).resolve()
assert Path("/usr/local/lib/python3.14/site-packages") in module_path.parents, module_path
print("Agent Rocko direct Python installation verified:", agent_rocko.__file__)
PY

# A retained WSL registration is permitted only after setup has installed the
# exact visible envelope.  The guardian build ID is derived from the immutable
# rootfs SHA-256 in artifact-manifest.json; persist that identity inside Linux
# so start.sh can fail closed instead of letting old code advertise a new ID.
if [[ "$AR_IMAGE_BUILD" == "1" ]]; then
  rm -f -- /etc/agent-rocko-build-id
else
  AR_ENVELOPE_MANIFEST="$AR_SOURCE/artifact-manifest.json" \
  "$AR_PYTHON" - <<'PY'
import json
import os
import re
from pathlib import Path

manifest_path = Path(os.environ["AR_ENVELOPE_MANIFEST"])
if not manifest_path.is_file() or manifest_path.is_symlink():
    raise SystemExit("Agent Rocko envelope manifest is missing or unsafe")
payload = manifest_path.read_bytes()
if not 1 <= len(payload) <= 64 * 1024:
    raise SystemExit("Agent Rocko envelope manifest is outside its byte bound")
manifest = json.loads(payload)
if manifest.get("schema_version") != "1.0.0" or manifest.get("product") != "agent-rocko":
    raise SystemExit("Agent Rocko envelope manifest identity is invalid")
rootfs_sha256 = manifest.get("rootfs_sha256")
if not isinstance(rootfs_sha256, str) or re.fullmatch(r"[0-9A-Fa-f]{64}", rootfs_sha256) is None:
    raise SystemExit("Agent Rocko envelope rootfs identity is invalid")
build_id = f"build-{rootfs_sha256.lower()}"
target = Path("/etc/agent-rocko-build-id")
temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
temporary.write_text(build_id + "\n", encoding="ascii")
os.chmod(temporary, 0o644)
os.replace(temporary, target)
PY
fi
