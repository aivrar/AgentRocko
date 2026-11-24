"""Native export never queues work; stale templates/runtime and cleanup fail closed."""

import copy
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.browser_control import (
    BrowserControlDriverFailure,
    BrowserControlInvalidRequest,
)
from agent_rocko.comfy_api import ComfyPrivateInstance
from agent_rocko.comfy_template_export import (
    compile_installed_template,
    export_on_browser_driver,
)
from agent_rocko.comfy_templates import ComfyTemplateCatalog
import agent_rocko.comfy_template_export as export_module

DOC = {
    "version": 0.4,
    "nodes": [{"id": 1, "type": "EmptyImage"}, {"id": 2, "type": "SaveImage"}],
    "links": [[1, 1, 0, 2, 0, "IMAGE"]],
}
GRAPH = {
    "1": {"class_type": "EmptyImage", "inputs": {}},
    "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}},
}
SCHEMA = {
    "EmptyImage": {"input": {"required": {}}, "output": ["IMAGE"]},
    "SaveImage": {
        "input": {"required": {"images": ["IMAGE", {}]}},
        "output": [],
        "output_node": True,
    },
}


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "stale_template",
        "changed_template",
        "generation",
        "schema",
        "stack",
        "invalid_graph",
        "driver",
        "cleanup",
    ],
)
def test_export_pins_template_and_instance_and_always_retires_owned_browser(
    tmp_path, fault, monkeypatch
):
    directory = tmp_path / "blueprints"
    directory.mkdir()
    path = directory / "example.json"
    path.write_text(json.dumps(DOC))
    catalog = ComfyTemplateCatalog(tmp_path, distributions=lambda: ())
    identity = catalog.list()["templates"][0]["template_id"]
    detail = catalog.get(identity)
    instance = ComfyPrivateInstance("comfy.test", "comfy.test", "127.0.0.1", 18388, 1)
    state = {"open": 0, "closed": 0, "resolve": 0, "schema": 0, "stack": 0}

    def stack(*args):
        state["stack"] += 1
        return {
            "core_version": "changed"
            if fault == "stack" and state["stack"] > 1
            else "test"
        }

    monkeypatch.setattr(export_module, "installed_stack_identity", stack)

    def resolve(_):
        state["resolve"] += 1
        return (
            replace(instance, generation=2)
            if fault == "generation" and state["resolve"] > 1
            else instance
        )

    def object_info():
        state["schema"] += 1
        return (
            {**SCHEMA, "Changed": {}}
            if fault == "schema" and state["schema"] > 1
            else SCHEMA
        )

    runtime = SimpleNamespace(
        instances=SimpleNamespace(resolve=resolve),
        _client=lambda _: SimpleNamespace(
            object_info=object_info, system_stats=lambda: {}
        ),
    )

    class Browser:
        def open_session(self, context, **kwargs):
            state["open"] += 1
            return {"session_id": "browser-owned"}

        def _submit(self, context, sid, operation, payload, **kwargs):
            assert sid == "browser-owned" and operation == "comfy.template_export"
            assert payload["document"] == DOC and payload["object_info"] == SCHEMA
            assert payload["endpoint"] == instance.endpoint
            if fault == "driver":
                raise BrowserControlDriverFailure("native export unavailable")
            if fault == "changed_template":
                path.write_text(json.dumps({**DOC, "extra": {"changed": True}}))
            graph = (
                {"1": {"class_type": "Unknown", "inputs": {}}}
                if fault == "invalid_graph"
                else GRAPH
            )
            return dict(
                workflow=copy.deepcopy(graph),
                serializer="native_comfy_frontend.graphToPrompt",
                frontend_resources_sha256="f" * 64,
                frontend_resource_count=1,
            )

        def close_session(self, context, sid):
            assert sid == "browser-owned"
            state["closed"] += 1
            if fault == "cleanup":
                raise BrowserControlDriverFailure("cleanup incomplete")

    arguments = dict(
        catalog=catalog,
        template_id=identity,
        expected_sha256="0" * 64
        if fault == "stale_template"
        else detail["document_sha256"],
        instance_id=instance.instance_id,
        runtime=runtime,
        browser=Browser(),
    )
    if fault:
        with pytest.raises(
            BrowserControlDriverFailure
            if fault == "cleanup"
            else ApplicationServiceError
        ):
            compile_installed_template(None, **arguments)
    else:
        result = compile_installed_template(None, **arguments)
        assert (
            result["workflow"] == GRAPH
            and result["queued"] is result["loads_weights"] is False
        )
        assert result["template_sha256"] == detail["document_sha256"]
    assert state["open"] == state["closed"] == (0 if fault == "stale_template" else 1)


@pytest.mark.parametrize(
    "document",
    [
        {},
        [],
        {"nodes": []},
        {**DOC, "version": True},
        {**DOC, "nodes": [DOC["nodes"][0], DOC["nodes"][0]]},
    ],
)
def test_junk_is_not_labeled_as_native_ui_template(tmp_path, document):
    folder = tmp_path / "blueprints"
    folder.mkdir()
    (folder / "broken.json").write_text(json.dumps(document))
    catalog = ComfyTemplateCatalog(tmp_path, distributions=lambda: ())
    with pytest.raises(ValueError):
        catalog.get(catalog.list()["templates"][0]["template_id"])


@pytest.mark.parametrize("mutation", [False, True])
def test_browser_export_fences_network_writes_websockets_and_other_origins(mutation):
    hooks = {}
    events = []

    class Route:
        def abort(self, reason):
            events.append("abort")

        def fallback(self):
            events.append("read")

        def fulfill(self, **kwargs):
            events.append(("schema", json.loads(kwargs["body"])) if kwargs.get('content_type') == 'application/json'
                          else ('synthetic', kwargs['status']))

    class Page:
        url = "about:blank"

        def on(self, name, callback):
            assert name == "response"
            hooks["response"] = callback

        def wait_for_function(self, *args, **kwargs):
            pass

        def evaluate(self, script, args):
            assert args["document"] == DOC
            if mutation:
                hooks["route"](
                    Route(),
                    SimpleNamespace(url="http://127.0.0.1:18388/prompt", method="POST"),
                )
            return dict(
                workflow=GRAPH, serializer="native_comfy_frontend.graphToPrompt"
            )

    def navigate(*args, **kwargs):
        hooks["response"](
            SimpleNamespace(
                url="http://127.0.0.1:18388/assets/front.js",
                status=200,
                body=lambda: b"native installed frontend",
            )
        )
        for url, method in [
            ("http://127.0.0.1:18388/settings", "POST"),
            ("https://example.com/exfil", "GET"),
            ("http://127.0.0.1:18388/view?filename=secret", "GET"),
            ("http://127.0.0.1:18388/assets/front.js", "GET"),
            ("http://127.0.0.1:18388/object_info", "GET"),
        ]:
            hooks["route"](Route(), SimpleNamespace(url=url, method=method))
        hooks["ws"](
            SimpleNamespace(
                connect_to_server=lambda: events.append("ws_connected"),
                close=lambda **kwargs: events.append("ws_closed"),
            )
        )

    driver = SimpleNamespace(
        _page=Page(),
        navigate=navigate,
        _context=SimpleNamespace(
            route=lambda pattern, fn: hooks.update(route=fn),
            route_web_socket=lambda pattern, fn: hooks.update(ws=fn),
        ),
    )

    def call():
        return export_on_browser_driver(
            driver,
            endpoint="http://127.0.0.1:18388",
            document=DOC,
            object_info=SCHEMA,
            timeout_ms=1000,
        )

    if mutation:
        with pytest.raises(BrowserControlInvalidRequest, match="mutation"):
            call()
    else:
        assert call()["workflow"] == GRAPH
    assert events == [
        "abort",
        "abort",
        ('synthetic', 404),
        "read",
        ("schema", SCHEMA),
    ] + (["abort"] if mutation else [])


@pytest.mark.parametrize("mismatch", [False, True])
def test_stack_identity_uses_real_package_metadata_and_refuses_incompatible_frontend(
    tmp_path, monkeypatch, mismatch
):
    from importlib.metadata import PackageNotFoundError

    for name in ("requirements.txt", "comfyui_version.py", "main.py"):
        (tmp_path / name).write_text("observed bytes")

    def distribution(name):
        versions = {
            "comfyui-frontend-package": "1.42.15",
            "comfyui-workflow-templates": "0.9.69",
        }
        if name not in versions:
            raise PackageNotFoundError(name)
        return SimpleNamespace(
            version=versions[name], read_text=lambda _: "entry,digest,size"
        )

    monkeypatch.setattr(export_module.importlib.metadata, "distribution", distribution)
    system = dict(
        comfyui_version="0.20.1",
        required_frontend_version="wrong" if mismatch else "1.42.15",
        required_templates_version="0.9.69",
        installed_templates_version="0.9.69",
    )
    if mismatch:
        with pytest.raises(ValueError, match="compatible set"):
            export_module.installed_stack_identity(tmp_path, system)
    else:
        observed = export_module.installed_stack_identity(tmp_path, system)
        assert observed["packages"]["comfyui-frontend-package"]["version"] == "1.42.15"
        assert set(observed["source_entry_sha256"]) == {
            "requirements.txt",
            "comfyui_version.py",
            "main.py",
        }


@pytest.mark.parametrize("fault", ["changed", "too_many", "body_error"])
def test_export_remembers_asset_failure_when_browser_swallows_listener_error(fault):
    hooks = {}
    class Page:
        url = "about:blank"
        def on(self, name, callback):
            hooks[name] = callback
        def wait_for_function(self, *args, **kwargs):
            pass
        def evaluate(self, *args):
            return {"workflow": GRAPH}
    def body():
        if fault == "body_error":
            raise RuntimeError("private transport text")
        return b"changed"
    def navigate(*args, **kwargs):
        values = [("front.js", lambda: b"native")]
        values += ([(f"{i}.js", lambda: b"x") for i in range(513)] if fault == "too_many"
                   else [("front.js", body)])
        for name, content in values:
            try:
                hooks["response"](SimpleNamespace(
                    url="http://127.0.0.1:18388/assets/" + name,
                    status=200, body=content,
                ))
            except Exception:
                pass  # An event dispatcher need not propagate listener failures.
    driver = SimpleNamespace(_page=Page(), navigate=navigate, _context=SimpleNamespace(
        route=lambda *args: None, route_web_socket=lambda *args: None,
    ))
    with pytest.raises(BrowserControlInvalidRequest, match="resource") as failure:
        export_on_browser_driver(driver, endpoint="http://127.0.0.1:18388",
                                 document=DOC, object_info=SCHEMA, timeout_ms=1000)
    assert "private transport" not in str(failure.value)


@pytest.mark.parametrize("expired", [False, True])
def test_native_export_stages_share_one_deadline(monkeypatch, expired):
    import time
    clock = [10.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    calls = []
    hooks = {}
    class Page:
        url = "about:blank"
        def on(self, name, callback):
            hooks[name] = callback
        def wait_for_function(self, *args, **kwargs):
            calls.append(("boot", kwargs["timeout"]))
            clock[0] += 0.9 if expired else 0.3
        def evaluate(self, script, arguments):
            calls.append(("export", arguments["timeout_ms"]))
            return {"workflow": GRAPH}
    def navigate(*args, **kwargs):
        calls.append(("navigate", kwargs["timeout_ms"]))
        clock[0] += 0.2
        hooks["response"](SimpleNamespace(url="http://127.0.0.1:18388/assets/front.js",
                                         status=200, body=lambda: b"native"))
    driver = SimpleNamespace(_page=Page(), navigate=navigate, _context=SimpleNamespace(
        route=lambda *args: None, route_web_socket=lambda *args: None,
    ))
    def call():
        return export_on_browser_driver(driver, endpoint="http://127.0.0.1:18388",
                                        document=DOC, object_info=SCHEMA, timeout_ms=1000)
    if expired:
        with pytest.raises(BrowserControlInvalidRequest, match="timed out"):
            call()
        assert [name for name, _ in calls] == ["navigate", "boot"]
    else:
        assert call()["workflow"] == GRAPH
        assert [name for name, _ in calls] == ["navigate", "boot", "export"]
        assert 999 <= calls[0][1] <= 1000
        assert 799 <= calls[1][1] <= 800
        assert 499 <= calls[2][1] <= 500
