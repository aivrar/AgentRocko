"""Baby step 8, step 5 (the small base): the build files. Real bash children run the start.sh server start and the
setup.sh payload-free source copy on stand-ins; the package list and pyproject are read as the build reads them."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
START = (ROOT / "packaging/linux/start.sh").read_text(encoding="utf-8")
SETUP = (ROOT / "packaging/linux/setup.sh").read_text(encoding="utf-8")
CHROMIUM_LIBS = ["libatk-bridge2.0-0t64", "libatk1.0-0t64", "libatspi2.0-0t64", "libnspr4", "libnss3",
                 "libxcomposite1", "libxdamage1"]
STUDIO_RUNTIME_LIBS = [
    "fluidsynth",
    "fonts-dejavu-core",
    "libasound2t64",
    "libcairo2",
    "libegl1",
    "libexif12",
    "libfontconfig1",
    "libgl1",
    "libglu1-mesa",
    "libwayland-client0",
    "libxkbcommon0",
    "libxrender1",
    "mesa-vulkan-drivers",
]


def _bash(script: str, cwd: Path, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", script], cwd=cwd, capture_output=True, text=True, timeout=60,
                          env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), **env}, check=False)


def _stub(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)
    return path


@pytest.mark.parametrize("case", ["selected", "none", "helper_fails"])
def test_start_sh_serves_through_the_wrapper_only_when_an_environment_is_selected(tmp_path, case):
    block = START[START.index("export AR_PYTHON_ENVIRONMENT_START=1"):]
    environment = tmp_path / "env-1"
    _stub(environment / "bin/python", 'echo "env $AR_PYTHON_ENVIRONMENT_START $*"\n')
    image = _stub(tmp_path / "python3.14", (
        'if [ "$4" = "agent_rocko.python_environment_use" ]; then\n'
        '  [ "$5" = "server-environment" ] || exit 9\n'
        '  [ -n "$STUB_FAIL" ] && { echo "half"; exit 1; }\n'
        '  [ -n "$STUB_SELECTED" ] && echo "$STUB_SELECTED"\n'
        '  exit 0\n'
        'fi\n'
        'echo "image $AR_PYTHON_ENVIRONMENT_START $*"\n'))
    script = ("set -Eeuo pipefail\nar_bootstrap_stage() { echo \"stage $1\" >&2; }\n"
              f"AR_PYTHON={image}\nAR_INSTALLED_SOURCE=/src\nAR_CHECKPOINT=/c.json\nAR_HOST=127.0.0.1\n"
              "AR_PORT=10190\n" + block)
    extra = {"selected": {"STUB_SELECTED": str(environment)}, "none": {}, "helper_fails": {"STUB_FAIL": "1"}}[case]
    result = _bash(script, tmp_path, **extra)
    assert result.returncode == 0, result.stderr
    serve = "/src/packaging/linux/run_service.py serve --checkpoint /c.json --host 127.0.0.1 --port 10190"
    if case == "selected":
        assert result.stdout.strip() == f"env 1 -B -X faulthandler {serve}"
        assert "stage python_serve_environment" in result.stderr
    else:  # Today's line, byte for byte in its arguments.
        assert result.stdout.strip() == f"image 1 -I -B -X faulthandler {serve}"
        assert "stage python_serve\n" in result.stderr + "\n"


def test_setup_sh_copies_config_without_the_installer_payloads(tmp_path):
    start = SETUP.index('tar -C "$AR_SOURCE"')
    block = SETUP[start:SETUP.index("-xpf -\n", start) + len("-xpf -\n")]
    source, installed = tmp_path / "stage", tmp_path / "installed"
    files = ["config/product/agent-rocko.json", "config/product/native-artifacts/x.tar.gz",
             "config/product/python-wheels/y-1-py3-none-any.whl", "config/product/component-pack-assets/a.blob",
             "config/product/component-pack-assets/b.npy", "config/product/component-pack-assets/c.json",
             "config/product/browser-runtime/chromium-headless-shell-1223.tar.gz",
             "config/product/component-locks/l.json"]
    for name in files:
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_text(name)
    installed.mkdir()
    result = _bash("set -Eeuo pipefail\n" + block, tmp_path, AR_SOURCE=str(source), AR_INSTALLED_SOURCE=str(installed))
    assert result.returncode == 0, result.stderr
    copied = sorted(path.relative_to(installed).as_posix() for path in installed.rglob("*") if path.is_file())
    assert copied == sorted(["config/product/agent-rocko.json", "config/product/component-pack-assets/c.json",
                             "config/product/browser-runtime/chromium-headless-shell-1223.tar.gz",
                             "config/product/component-locks/l.json"])
    assert (installed / "config/product/agent-rocko.json").read_text() == "config/product/agent-rocko.json"


def test_setup_sh_base_packages_and_chromium_step_need_no_group(tmp_path):
    array = SETUP[SETUP.index("runtime_packages=("):]
    array = array[:array.index("\n)\n") + 3]
    result = _bash(array + 'printf "%s\\n" "${runtime_packages[@]}"\n', tmp_path)
    packages = result.stdout.split()
    assert "libfluidsynth3" in packages and all(lib in packages for lib in CHROMIUM_LIBS)
    assert all(lib in packages for lib in STUDIO_RUNTIME_LIBS)
    assert "chromium_headless_shell-1223 ]]" not in SETUP  # No longer added only when Chromium is already there.
    condition = next(line for line in SETUP.splitlines() if "install_browser_runtime" in line
                     or ("python.browser-control" in line and line.startswith("if ")))
    assert condition.startswith("if ")
    test = condition[len("if "):].rsplit("; then", 1)[0]
    for image_build, groups, expected in (("1", "", "yes"), ("0", "", "no"), ("0", "python.browser-control", "yes")):
        result = _bash(f'AR_IMAGE_BUILD={image_build}; AR_PYTHON_GROUPS={groups}\nif {test}; then echo yes; '
                       'else echo no; fi\n', tmp_path)
        assert result.stdout.strip() == expected, (image_build, groups)
    distro = json.loads((ROOT / "packaging/linux/distro-build.json").read_text(encoding="utf-8"))
    assert {"libfluidsynth3", *CHROMIUM_LIBS, *STUDIO_RUNTIME_LIBS} <= set(distro["runtime_system_packages"])


def test_pyproject_ships_the_set_lock_and_w1_but_no_payloads():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    setuptools = project["tool"]["setuptools"]
    assert "python_set/*.json" in setuptools["package-data"]["agent_rocko"]
    assert list((ROOT / "src/agent_rocko").glob("python_set/*.json"))  # The lock the pattern carries.
    data_files = setuptools["data-files"]
    assert "agent_rocko_config/product/native-artifacts" not in data_files
    assert "agent_rocko_config/product/python-wheels" not in data_files
    assert data_files["agent_rocko_config/product/component-pack-assets"] == [
        "config/product/component-pack-assets/*.json"]
    pins = dict(re.findall(r"^([A-Za-z0-9_.-]+)==(\S+)$",
                           (ROOT / "packaging/linux/requirements/qualified-core-cp314.lock").read_text(),
                           flags=re.MULTILINE))
    dependencies = dict(item.split("==") for item in project["project"]["dependencies"])
    for name in ("jsonschema", "packaging", "PyYAML", "cryptography", "lmstudio"):
        assert dependencies[name] == pins[name], name
