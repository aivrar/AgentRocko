import io
import json
import queue
import time
from types import SimpleNamespace

import pytest
from PIL import Image

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.browser_control import (
    BrowserControlCancelled, _PlaywrightSessionDriver, _WorkerState, _WorkItem,
    _execute_worker_item, build_browser_control_application_service_binding,
)
from agent_rocko.browser_vision import BrowserVision, _Cancellation
from agent_rocko.artifact_archive import retention_plan
from tests.foundation.test_browser_control import _context, _runtime


def test_storage_cleanup_cannot_select_an_image_during_vision_inference(tmp_path):
    runtime, handle, locate, _, _, _, _, fleet = _setup(tmp_path)
    infer = fleet.infer
    def protected(route, request, **kwargs):
        plan = retention_plan(runtime.artifact_store, category='browser', max_total_gb=0)
        assert plan['media_count'] == 1 and not plan['candidates']
        return infer(route, request, **kwargs)
    fleet.infer = protected
    try:
        result = handle(_context(), locate)
        plan = retention_plan(runtime.artifact_store, category='browser', max_total_gb=0)
        assert [row['artifact_id'] for row in plan['candidates']] == [result['artifact_id']]
    finally:
        runtime.stop_all()


def _setup(tmp_path):
    runtime = _runtime(tmp_path)
    session = runtime.open_session(_context(), viewport=(1280, 800))["session_id"]
    driver = runtime.driver_factory.drivers[0]
    clicked = []
    driver._page = SimpleNamespace(url="https://example.com/", mouse=SimpleNamespace(click=lambda x, y: clicked.append((x, y))))
    with Image.new("RGB", (1280, 800), "white") as image, io.BytesIO() as output:
        image.save(output, format="PNG")
        png = output.getvalue()
    capture = {"png": png, "width": 1280, "height": 800, "url": driver._page.url}
    driver.vision_capture = lambda **_: dict(capture)
    driver.vision_click = lambda **kwargs: _PlaywrightSessionDriver.vision_click(driver, **kwargs)
    calls = []
    replies = ['{"found":true,"x":500,"y":250}']

    def infer(route, request, **kwargs):
        assert route == "local.vision"
        assert kwargs["expected_worker_generation"] == 3
        assert len(request.messages[-1].image_artifact_ids) == 1
        calls.append(request)
        return SimpleNamespace(result=SimpleNamespace(content=replies[-1]))

    fleet = SimpleNamespace(list_status=lambda **_: [{"route_ref": "local.vision", "served_model_id": "vision-model",
        "request_context_tokens": 8192, "available_capacity": 1, "published": True, "projector": {"runtime_vision_verified": True}}],
        execution_binding=lambda route: SimpleNamespace(worker_generation=3, configuration_sha256="a" * 64, context_tokens=8192), infer=infer)
    binding = build_browser_control_application_service_binding(runtime, model_fleet=fleet)
    locate = {"action": "vision.locate", "session_id": session, "route_ref": "local.vision", "prompt": "Continue button"}
    return runtime, binding.handler, locate, capture, clicked, calls, replies, fleet


def test_grounded_click_requires_same_owner_confirmation_and_fresh_screen_and_cannot_replay(tmp_path):
    runtime, handle, locate, capture, clicked, calls, _, _ = _setup(tmp_path)
    try:
        found = handle(_context(), locate)
        assert found["x"] == 640 and found["y"] == 200 and not clicked
        click = {"action": "vision.click", "session_id": locate["session_id"], "grounding_id": found["grounding_id"]}
        with pytest.raises(ApplicationServiceError):
            handle(_context(), click)
        with pytest.raises(ApplicationServiceError):
            handle(_context("bob"), {**click, "confirm": True})
        capture["url"] += "changed"
        with pytest.raises(ApplicationServiceError, match="screen changed"):
            handle(_context(), {**click, "confirm": True})
        assert not clicked
        fresh = handle(_context(), locate)
        assert handle(_context(), {**click, "confirm": True, "grounding_id": fresh["grounding_id"]})["clicked"]
        assert clicked == [(640, 200)]
        with pytest.raises(ApplicationServiceError, match="locate it again"):
            handle(_context(), {**click, "confirm": True, "grounding_id": fresh["grounding_id"]})
        assert len(calls) == 2 and len(clicked) == 1
    finally:
        runtime.stop_all()


@pytest.mark.parametrize("reply", ['{"found":true,"x":1000,"y":0}', '{"found":true,"x":false,"y":1}',
                                   '{"found":false,"x":1,"y":1}', 'click(10,20)'])
def test_invalid_grounding_never_becomes_click_authority(tmp_path, reply):
    runtime, handle, locate, _, clicked, _, replies, _ = _setup(tmp_path)
    try:
        replies.append(reply)
        with pytest.raises(ApplicationServiceError, match="no click"):
            handle(_context(), locate)
        assert not clicked
    finally:
        runtime.stop_all()


def test_image_description_ocr_uses_artifacts_and_unqualified_routes_do_not_infer(tmp_path):
    runtime, handle, locate, _, clicked, calls, replies, fleet = _setup(tmp_path)
    try:
        replies.append("Visible text: Continue")
        result = handle(_context(), {**locate, "action": "vision.describe", "prompt": "Read the text"})
        assert result["content"] == "Visible text: Continue"
        assert "grounding_id" not in result and not clicked
        assert result["artifact_id"] == calls[-1].messages[-1].image_artifact_ids[0]
        assert "base64" not in json.dumps(calls[-1].as_dict())
        fleet.list_status = lambda **_: []
        assert BrowserVision(runtime, fleet).routes() == []
        with pytest.raises(ApplicationServiceError, match="verified vision"):
            handle(_context(), locate)
        assert len(calls) == 1
    finally:
        runtime.stop_all()


def test_cancelled_queued_browser_work_and_shutdown_cannot_continue_vision(tmp_path):
    touched = []
    state = _WorkerState(SimpleNamespace(vision_click=lambda **_: touched.append(True)))
    with pytest.raises(BrowserControlCancelled):
        _execute_worker_item(state, _WorkItem("vision.click", {}, queue.Queue(), lambda: True))
    assert not touched
    runtime = _runtime(tmp_path)
    signal = _Cancellation(_context(), time.monotonic() + 60, runtime)
    assert not signal.is_set()
    runtime.stop_all()
    assert signal.is_set()
