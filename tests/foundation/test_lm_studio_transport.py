import pytest
from types import SimpleNamespace

from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest, ModelRoute, OpenAICompatibleModelAdapter

from agent_rocko.lm_studio import LMStudioManagement
from agent_rocko.lm_studio_transport import wsl_default_route


def test_wsl_gateway_comes_from_route_not_dns():
    route = "Iface Destination Gateway Flags RefCnt Use Metric Mask\neth0 00000000 01F017AC 0003 0 0 10 00000000\n"
    assert wsl_default_route(route) == "172.23.240.1"
    with pytest.raises(RuntimeError, match="No private"):
        wsl_default_route("Iface Destination Gateway Flags RefCnt Use Metric Mask\n")
    with pytest.raises(RuntimeError, match="ambiguous"):
        wsl_default_route(route + "eth1 00000000 01F117AC 0003 0 0 10 00000000\n")


def test_logical_endpoint_survives_transport_port_changes():
    class Transport:
        port = 45001

        def endpoint(self):
            return f"http://172.23.240.1:{self.port}"

    transport = Transport()
    management = LMStudioManagement("http://127.0.0.1:1234/v1", transport=transport)
    assert management.endpoint == "http://127.0.0.1:1234"
    assert management.api_endpoint.endswith(":45001")
    transport.port = 45002
    assert management.endpoint == "http://127.0.0.1:1234"
    assert management.api_endpoint.endswith(":45002")


@pytest.mark.parametrize("endpoint", ["http://8.8.8.8:1234", "http://example.com:1234", "http://172.23.240.1:1234/private", "http://user:secret@172.23.240.1:1234", "http://0.0.0.0:1234"])
def test_owned_transport_rejects_external_or_ambiguous_bindings(endpoint):
    adapter = OpenAICompatibleModelAdapter(ModelRoute("lmstudio", "http://127.0.0.1:1234/v1", "loaded"),
        local_transport=SimpleNamespace(endpoint=lambda: endpoint))
    with pytest.raises(ModelProviderError) as failure:
        adapter.execute(ModelRequest("bad-bridge", (ModelMessage("user", "hello"),)))
    assert failure.value.code == "privacy_violation"


def test_host_transport_uses_http_with_logical_route_and_original_api_path():
    import json
    from http.server import BaseHTTPRequestHandler
    from .test_model_provider import RunningServer

    observed = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            observed.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            body = b'{"choices":[{"message":{"role":"assistant","content":"42"},"finish_reason":"stop"}]}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with RunningServer(Handler) as server:
        transport = SimpleNamespace(endpoint=lambda: f"http://127.0.0.1:{server.server_port}")
        route = ModelRoute("lmstudio", "http://127.0.0.1:1234/v1", "loaded")
        adapter = OpenAICompatibleModelAdapter(route, local_transport=transport)
        result = adapter.execute(ModelRequest("bridge-http", (ModelMessage("user", "19+23"),), stream=False))
    assert result.content == "42"
    assert adapter.route.endpoint == "http://127.0.0.1:1234/v1"
    assert observed[0][0] == "/v1/chat/completions"
    assert observed[0][1]["model"] == "loaded"
