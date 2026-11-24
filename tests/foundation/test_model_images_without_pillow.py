"""Baby step 8: AR serves on the image's own packages. Pillow is loaded where an image is prepared, so a start without
it still serves, and a call that needs it is refused in plain words. Runs a real child Python with a blocker on PIL."""
import json
import os
import subprocess
import sys
import textwrap

CHILD = textwrap.dedent("""
    import importlib.abc, json, sys

    class NoPillow(importlib.abc.MetaPathFinder):
        def find_spec(self, name, path=None, target=None):
            if name == "PIL" or name.startswith("PIL."):
                raise ModuleNotFoundError("No module named 'PIL'", name="PIL")
            return None

    sys.meta_path.insert(0, NoPillow())
    result = {}
    import agent_rocko.model_images as model_images
    from agent_rocko.browser_vision import BrowserVision  # what the start builds (browser_control.py)
    from agent_rocko.model_provider import ModelProviderError
    result["imports"] = BrowserVision.__name__
    result["limits"] = [list(model_images.model_image_limits(32768, 1)), list(model_images.model_image_limits(4096, 1))]
    checks = []
    try:
        model_images.prepare_model_image(None, "sha256:" + "a" * 64, check_active=lambda: checks.append(1))
    except ModelProviderError as error:
        result["refusal"] = {"code": error.code, "message": str(error)}
    result["checked_before_refusal"] = len(checks)
    result["pil_loaded"] = any(name == "PIL" or name.startswith("PIL.") for name in sys.modules)
    print(json.dumps(result))
""")


def test_without_pillow_the_start_imports_and_an_image_call_is_refused_in_plain_words():
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(path for path in sys.path if path))
    done = subprocess.run([sys.executable, "-c", CHILD], capture_output=True, text=True, timeout=120, env=env)
    assert done.returncode == 0, done.stderr[-2000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["imports"] == "BrowserVision"
    assert result["limits"] == [[1024, 8192], [512, 4096]]
    assert result["refusal"] == {
        "code": "vision_unavailable",
        "message": "Image handling needs AR's Python packages, and they are not loaded in this start. "
                   "Nothing was sent to the model."}
    assert result["checked_before_refusal"] == 0  # refused before the artifact store is read
    assert result["pil_loaded"] is False
