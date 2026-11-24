import base64
import io
import json
import sys
from http.server import BaseHTTPRequestHandler

import pytest
from PIL import Image

from agent_rocko.model_images import model_image_limits, prepare_model_image
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest, OpenAICompatibleModelAdapter
from agent_rocko.model_request_context import encode_http_model_request
from agent_rocko.product_artifacts import ProductArtifactStore
from tests.foundation.test_model_provider import RunningServer, _route


def _image(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    with Image.new("RGB", (1200, 600), "red") as image, io.BytesIO() as output:
        image.save(output, format="PNG")
        manifest = store.put_bytes(output.getvalue(), media_type="image/png", producer="test")
    return store, manifest.artifact_id


def test_image_request_uses_verified_artifact_not_a_path_or_url_and_keeps_archive_compact(tmp_path):
    store, identity = _image(tmp_path)
    request = ModelRequest("image-test", (ModelMessage("user", "Describe this image", image_artifact_ids=(identity,)),),
                           stream=False, max_output_tokens=128)
    observed = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            observed.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            body = json.dumps({"choices": [{"message": {"content": "Red image"}, "finish_reason": "stop"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with RunningServer(Handler) as server:
        route = _route(server)
        adapter = OpenAICompatibleModelAdapter(route, context_tokens=8192, image_artifact_store=store)
        assert adapter.execute(request).content == "Red image"
        with pytest.raises(ModelProviderError) as small:
            OpenAICompatibleModelAdapter(route, context_tokens=4096, image_artifact_store=store).execute(request)
        assert small.value.code == "context_budget_exhausted"
        with pytest.raises(ModelProviderError) as unsupported:
            OpenAICompatibleModelAdapter(route).execute(request)
        assert unsupported.value.code == "vision_unavailable"
        with pytest.raises(ValueError, match="resolved"):
            encode_http_model_request(route, request)
    assert len(observed) == 1
    content = observed[0]["messages"][0]["content"]
    assert content[0] == {"type": "text", "text": "Describe this image"}
    with Image.open(io.BytesIO(base64.b64decode(content[1]["image_url"]["url"].split(",", 1)[1]))) as image:
        assert image.size == (512, 256)
    archived = json.dumps(request.as_dict())
    assert identity in archived and "base64" not in archived and len(archived) < 1024


def test_image_preparation_rejects_false_types_corruption_and_unbounded_identity_lists(tmp_path):
    store, identity = _image(tmp_path)
    false = store.put_bytes(b"not an image", media_type="image/png", producer="test")
    with pytest.raises(OSError):
        prepare_model_image(store, false.artifact_id, check_active=lambda: None)
    for ids in [("https://example.com/image.png",), ("C:/secret.png",), (identity,) * 3]:
        with pytest.raises(ValueError):
            ModelMessage("user", "look", image_artifact_ids=ids)
    with pytest.raises(ValueError, match="only user"):
        ModelMessage("system", "look", image_artifact_ids=(identity,))


def test_image_detail_adapts_to_context_and_cli_cannot_silently_drop_images(tmp_path):
    from agent_rocko.native_cli_provider import CodexCliModelAdapter

    store, identity = _image(tmp_path)
    assert model_image_limits(8192, 1) == (512, 4096)
    assert model_image_limits(16384, 1) == (1024, 8192)
    assert model_image_limits(16384, 2) == (512, 4096)
    prepared = prepare_model_image(store, identity, check_active=lambda: None, max_side=1024)
    with Image.open(io.BytesIO(base64.b64decode(prepared["image_url"]["url"].split(",", 1)[1]))) as image:
        assert image.size == (1024, 512)
    adapter = CodexCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    with pytest.raises(ModelProviderError) as refused:
        adapter.execute(ModelRequest("image-cli", (ModelMessage("user", "look", image_artifact_ids=(identity,)),)))
    assert refused.value.code == "vision_unavailable"
