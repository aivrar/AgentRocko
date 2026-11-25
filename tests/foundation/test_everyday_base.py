"""The three everyday media features fit on the image's direct Python."""
import json
import re
import runpy
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
REQUIREMENTS = ROOT / "packaging/linux/requirements"


def test_everyday_base_wheels_match_the_shared_set_and_skip_the_optional_media_stack():
    shared = json.loads((ROOT / "src/agent_rocko/python_set/python-set-cp314.lock.json").read_text())
    packages = {row["name"]: row for row in shared["packages"]}
    core = {name.replace("_", "-"): version for name, version in re.findall(
        r"^([\w.-]+)==([^\s]+)$", (REQUIREMENTS / "qualified-core-cp314.lock").read_text().lower(), re.M
    )}
    lock = REQUIREMENTS / "qualified-everyday-cp314.lock"
    added = set()
    for line in lock.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        pin, sha256 = line.split(" --hash=sha256:")
        name, version = pin.split("==")
        assert name not in added and name not in core
        assert version == packages[name]["version"] and sha256 in packages[name]["hashes"]
        added.add(name)
    required = {*shared["groups"]["python.service-core"], "pillow"}
    assert added == required - core.keys()
    assert all(core[name] == packages[name]["version"] for name in required & core.keys())
    assert not {"numpy", "scipy", "soundfile", "librosa", "opencv-python-headless"} & (added | core.keys())
    setup = (ROOT / "packaging/linux/setup.sh").read_text()
    assert 'if [[ "$AR_IMAGE_BUILD" == "1" && "$AR_REUSE_QUALIFIED_PYTHON" != "1" ]]; then\n  everyday_lock=' in setup
    assert 'export PIP_NO_INDEX=1' in setup
    assert lock.name in setup and '--require-hashes' in setup and '--only-binary=:all:' in setup


def test_image_verification_refuses_a_missing_or_mismatched_everyday_pin(monkeypatch):
    verifier = runpy.run_path(str(ROOT / "packaging/linux/verify_everyday_python.py"))["verify_everyday"]
    from importlib.metadata import PackageNotFoundError
    from types import SimpleNamespace

    def distribution(name):
        if name == "pillow":
            raise PackageNotFoundError(name)
        return SimpleNamespace(version="0.0", files=[])

    monkeypatch.setitem(verifier.__globals__, "distribution", distribution)
    with pytest.raises(ValueError, match=r"pillow==12\.3\.0.*A full image build is required"):
        verifier(REQUIREMENTS / "qualified-everyday-cp314.lock")


def test_speech_gateway_health_registers_without_optional_media_imports(tmp_path):
    for module in ("fastapi", "python_multipart", "uvicorn"):
        pytest.importorskip(module)
    child = r'''
import asyncio
import importlib.abc
import os
import sys
from pathlib import Path

source, root = map(Path, sys.argv[1:])
sys.path[:0] = [str(source / 'src'), str(source / 'engines/tts_server/server')]
for name in ('STATE', 'CACHE', 'RUN', 'LOG'):
    os.environ['AR_' + name + '_ROOT'] = str(root / name.lower())
os.environ['AR_INSTALLED_SOURCE'] = str(source)

import config
config.OUTPUT_DIR.mkdir(parents=True)
config.setup_environment = lambda: None  # The import proves routing without opening a listener or running its setup.

class NoOptionalMedia(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name.partition('.')[0] in {'numpy', 'scipy', 'soundfile', 'librosa', 'pydub', 'cv2'}:
            raise ModuleNotFoundError(name)

sys.meta_path.insert(0, NoOptionalMedia())
import tts_api_server as gateway
from agent_rocko.shared_media import SHARED_MEDIA_INSTALL_MESSAGE
assert asyncio.run(gateway.health())['worker_count'] == 0
assert gateway.app.openapi()['paths']['/health']
try:
    asyncio.run(gateway.audio_render(None))
except gateway.HTTPException as exc:
    assert exc.status_code == 503
    assert 'about 200 MB' in exc.detail and 'python.media-core' in exc.detail
else:
    raise AssertionError('Audio render ran without the optional media packages')

gateway._require_runtime_content_http = lambda model: None
try:
    asyncio.run(gateway.tts_model_submit('speecht5', gateway.PipelineTTSRequest(text='Hello.')))
except gateway.HTTPException as exc:
    assert exc.status_code == 503 and exc.detail == SHARED_MEDIA_INSTALL_MESSAGE, exc.detail
else:
    raise AssertionError('Speech accepted a job without SoundFile')
assert not list(gateway.JOBS_DIR.iterdir())

import httpx

class UnreadableBody(httpx.AsyncByteStream):
    async def __aiter__(self):
        raise AssertionError('Voice upload body was read before the dependency check')
        yield b''

async def check_upload():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gateway.app), base_url='http://test') as client:
        response = await client.post('/api/voices/upload', content=UnreadableBody(), headers={
            'content-type': 'multipart/form-data; boundary=test', 'x-tts-api-token': gateway._API_TOKEN})
    assert response.status_code == 503 and response.json()['detail'] == SHARED_MEDIA_INSTALL_MESSAGE
    assert not list(gateway.VOICE_DIR.iterdir())

asyncio.run(check_upload())
'''
    result = subprocess.run([sys.executable, "-I", "-B", "-c", child, str(ROOT), str(tmp_path)],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
