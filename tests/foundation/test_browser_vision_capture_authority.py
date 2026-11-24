"""Image analysis must not turn a quoted artifact hash into read authority."""
import time
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.browser_control import build_browser_control_application_service_binding
import agent_rocko.browser_vision as vision_module
import agent_rocko.browser_control as control_module
from tests.foundation.test_browser_control import _context
from tests.foundation.test_browser_vision import _setup
from tests.foundation.test_canvas_managed_preview import publish_and_open


def test_quoted_capture_id_does_not_authorize_another_owner(tmp_path):
    runtime, handle, request, _, _, calls, replies, _ = _setup(tmp_path)
    try:
        replies.append('Visible text: Continue')
        own = handle(_context(), {**request, 'action':'vision.describe'})
        explicit = {k:v for k,v in request.items() if k != 'session_id'}
        explicit.update(action='vision.describe', artifact_id=own['artifact_id'])
        assert handle(_context(), explicit)['artifact_id'] == own['artifact_id']
        failures=[]
        for artifact in (own['artifact_id'], 'sha256:'+'0'*64):
            with pytest.raises(ApplicationServiceError) as failure:
                handle(_context('bob'), {**explicit,'artifact_id':artifact})
            failures.append((failure.value.status, str(failure.value)))
        assert failures[0] == failures[1]
        assert len(calls) == 2
    finally:
        runtime.stop_all()


def test_explicit_vision_timeout_includes_capture_and_inference(tmp_path):
    runtime, handle, request, _, _, calls, replies, fleet = _setup(tmp_path)
    try:
        replies.append('Visible text: Continue')
        infer = fleet.infer
        deadlines=[]
        capture_timeouts=[]
        submit=runtime._submit
        def capture(context, session, action, arguments, **kwargs):
            capture_timeouts.append((arguments['timeout_ms'],kwargs['timeout_seconds']))
            return submit(context,session,action,arguments,**kwargs)
        runtime._submit=capture
        def inspect(route, model_request, **kwargs):
            deadlines.append(kwargs['cancellation'].deadline)
            return infer(route, model_request, **kwargs)
        fleet.infer = inspect
        start=time.monotonic()
        handle(_context(), {**request,'action':'vision.describe','timeout_seconds':3})
        assert start + 2.5 <= deadlines[0] <= start + 3.5
        assert capture_timeouts == [(3000,3)]
        assert len(calls) == 1
    finally:
        runtime.stop_all()


def test_old_or_unrelated_image_has_same_refusal_as_missing_id(tmp_path):
    runtime, handle, request, capture, _, calls, _, _ = _setup(tmp_path)
    try:
        old=runtime.artifact_store.put_bytes(capture['png'],media_type='image/png',
            producer='browser.control',provenance={'capability_id':'browser.control'},metadata={'format':'png'})
        explicit={k:v for k,v in request.items() if k != 'session_id'}
        failures=[]
        for artifact in (old.artifact_id,'sha256:'+'0'*64,'',[],None):
            with pytest.raises(ApplicationServiceError) as failure:
                handle(_context(), {**explicit,'action':'vision.describe','artifact_id':artifact})
            failures.append((failure.value.status,str(failure.value)))
        assert failures[:4] == [failures[0]]*4
        assert not calls
    finally:
        runtime.stop_all()


def test_identical_captures_allow_each_actual_owner_without_mutating_metadata(tmp_path):
    runtime, handle, request, capture, _, calls, replies, _ = _setup(tmp_path)
    try:
        replies.append('Visible text: Continue')
        first=handle(_context(),{**request,'action':'vision.describe'})
        before=runtime.artifact_store.require(first['artifact_id']).as_dict()
        other=runtime.open_session(_context('bob'),viewport=(1280,800))['session_id']
        runtime.driver_factory.drivers[-1].vision_capture=lambda **_: dict(capture)
        second=handle(_context('bob'),{**request,'action':'vision.describe','session_id':other})
        assert first['artifact_id'] == second['artifact_id']
        assert runtime.artifact_store.require(first['artifact_id']).as_dict() == before
        assert len(calls) == 2
    finally:
        runtime.stop_all()


def test_capture_authority_expires_and_is_cleared_on_shutdown(tmp_path,monkeypatch):
    runtime, handle, request, _, _, calls, replies, _ = _setup(tmp_path)
    try:
        replies.append('Visible text: Continue')
        first=handle(_context(),{**request,'action':'vision.describe'})
        with monkeypatch.context() as patch:
            patch.setattr(control_module,'time',SimpleNamespace(monotonic=lambda:time.monotonic()+601))
            with pytest.raises(ApplicationServiceError,match='recapture'):
                handle(_context(),{**request,'action':'vision.describe','artifact_id':first['artifact_id']})
        assert len(calls) == 1
    finally:
        runtime.stop_all()
    assert not runtime._captured_images


def test_authorized_canvas_observation_discloses_only_its_exact_capture(tmp_path):
    values, identity=publish_and_open(tmp_path/'canvas')
    _, _, _, context, browser, previews, services, _, _=values
    other_runtime, _, _, _, _, calls, replies, fleet=_setup(tmp_path/'fleet')
    handle=build_browser_control_application_service_binding(browser,model_fleet=fleet).handler
    try:
        replies.append('Visible text: Play')
        observed=services.invoke('canvases.read',context,{'action':'preview.view',**identity})
        assert observed.ok, observed.as_dict()
        artifact=observed.result['screenshot']['artifact']['artifact_id']
        assert set(browser._captured_images) == {(context.principal.principal_id,artifact)}
        payload={'action':'vision.describe','route_ref':'local.vision','artifact_id':artifact,'prompt':'Read the button'}
        assert handle(context,payload)['content'] == 'Visible text: Play'
        with pytest.raises(ApplicationServiceError,match='recapture'):
            handle(_context('foreign'),payload)
        assert len(calls) == 1
    finally:
        previews.stop_all()
        browser.stop_all()
        other_runtime.stop_all()


@pytest.mark.parametrize('timeout',[True,0,-1,121,1.5,'3'])
def test_invalid_vision_timeout_fails_before_capture_or_inference(tmp_path,timeout):
    runtime, handle, request, _, _, calls, _, _=_setup(tmp_path)
    def forbidden(*args,**kwargs):
        raise AssertionError('invalid request reached capture')
    runtime._submit=forbidden
    try:
        with pytest.raises(ApplicationServiceError,match='timeout_seconds'):
            handle(_context(),{**request,'action':'vision.describe','timeout_seconds':timeout})
        assert not calls
    finally:
        runtime.stop_all()


def test_capture_that_consumes_timeout_does_not_start_inference(tmp_path,monkeypatch):
    runtime, handle, request, _, _, calls, _, _=_setup(tmp_path)
    clock=[100.0]
    fake=SimpleNamespace(monotonic=lambda:clock[0],time_ns=time.time_ns)
    monkeypatch.setattr(vision_module,'time',fake)
    submit=runtime._submit
    def capture(*args,**kwargs):
        result=submit(*args,**kwargs)
        clock[0]+=4
        return result
    runtime._submit=capture
    try:
        with pytest.raises(ApplicationServiceError,match='no inference was started'):
            handle(_context(),{**request,'action':'vision.describe','timeout_seconds':3})
        assert not calls
    finally:
        runtime.stop_all()
