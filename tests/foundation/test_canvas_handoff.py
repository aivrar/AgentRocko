"""One-call immutable workspace handoff: permission, revision and retry safety."""
import hashlib
from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, build_application_service_registry
from agent_rocko.canvas_authority import CanvasAuthority
from agent_rocko.canvas_application_services import build_canvas_application_service_bindings
from agent_rocko.product_artifacts import ProductArtifactConflict
from .test_canvas_application_services import _context
from .test_workspace_experiments import _authority


def setup(tmp_path):
    workspace = _authority(tmp_path)
    source = workspace.workspace_root / 'report.md'
    source.write_text('# Research\nOwned output.',encoding='utf-8')
    canvas = CanvasAuthority(tmp_path/'canvas.sqlite3',artifact_store=workspace.artifact_store)
    receipt = canvas.create(owner_capsule_id='capsule-1',session_id='session-1',name='Work',command_id='create',principal_id='capsule-1',canvas_id='canvas-1')
    context = replace(_context(),principal=ApplicationPrincipal.internal('capsule-1',('canvases:read','canvases:manage','workspaces:read','workspaces:manage')))
    registry = build_application_service_registry(build_canvas_application_service_bindings(canvas,workspace=workspace))
    request = {'action':'attach','canvas_id':'canvas-1','command_id':'attach-1','node_id':'file-1','expected_revision':receipt.revision,'expected_change_token':receipt.change_token,'workspace_path':'report.md','expected_sha256':hashlib.sha256(source.read_bytes()).hexdigest()}
    return workspace,source,canvas,context,registry,request


def test_review_and_attach_once_keep_original_and_reference_then_replay_without_file(tmp_path):
    workspace,source,canvas,context,registry,request = setup(tmp_path)
    review = registry.invoke('canvases.read',context,{'action':'inspect_workspace_file','canvas_id':'canvas-1','path':'report.md'})
    assert review.ok, review.as_dict()
    assert review.result['sha256'] == request['expected_sha256']
    assert workspace.artifact_store.get(review.result['artifact_id']) is None
    result = registry.invoke('canvases.manage',context,request)
    assert result.ok, result.as_dict()
    assert source.read_text(encoding='utf-8') == '# Research\nOwned output.'
    assert canvas.read('canvas-1',principal_id='capsule-1').revision == 2
    saved = workspace.artifact_store.require(result.result['artifact_id'])
    assert saved.media_type == 'text/plain'
    with pytest.raises(ProductArtifactConflict):
        workspace.artifact_store.delete(saved.artifact_id, confirmation='delete:'+saved.artifact_id)
    source.unlink()
    replay = registry.invoke('canvases.manage',context,request)
    assert replay.ok and replay.result['replayed'] and replay.result['revision'] == 2
    assert registry.invoke('canvases.manage',context,{**request,'label':'different'}).status == 409


def test_scope_canvas_ownership_and_stale_revision_fail_before_capture(tmp_path,monkeypatch):
    workspace,source,canvas,context,registry,request = setup(tmp_path)
    def forbidden(*args,**kwargs):
        pytest.fail('unauthorized/stale request must not capture a file')
    monkeypatch.setattr(workspace,'capture_artifact_file',forbidden)
    assert registry.invoke('canvases.manage',_context(),request).status == 403
    foreign = replace(context,principal=ApplicationPrincipal.internal('intruder',context.principal.scopes))
    assert registry.invoke('canvases.manage',foreign,request).status == 403
    assert registry.invoke('canvases.manage',context,{**request,'expected_revision':2}).status == 409
    assert registry.invoke('canvases.manage',replace(context,cancel_event=_context(cancelled=True).cancel_event),request).status == 409
    assert canvas.read('canvas-1',principal_id='capsule-1').revision == 1


def test_changed_review_never_imports_wrong_bytes_or_changes_canvas(tmp_path):
    workspace,source,canvas,context,registry,request = setup(tmp_path)
    source.write_text('changed',encoding='utf-8')
    result = registry.invoke('canvases.manage',context,request)
    assert result.status == 409, result.as_dict()
    assert workspace.artifact_store.get('sha256:'+hashlib.sha256(b'changed').hexdigest()) is None
    assert canvas.read('canvas-1',principal_id='capsule-1').revision == 1


@pytest.mark.parametrize('path',['../report.md','/report.md','C:/report.md','report.md:secret','./report.md','folder//file',''])
def test_workspace_file_paths_are_relative_and_single(tmp_path,path):
    workspace,source,canvas,context,registry,request = setup(tmp_path)
    result=registry.invoke('canvases.read',context,{'action':'inspect_workspace_file','canvas_id':'canvas-1','path':path})
    assert result.status==400,result.as_dict()


def test_directory_empty_and_oversized_files_are_not_publications(tmp_path):
    workspace,source,canvas,context,registry,request=setup(tmp_path)
    (workspace.workspace_root/'folder').mkdir()
    (workspace.workspace_root/'empty').write_bytes(b'')
    with (workspace.workspace_root/'large').open('wb') as stream:
        stream.truncate(16*1024*1024+1)
    for path in ['folder','empty','large']:
        result=registry.invoke('canvases.read',context,{'action':'inspect_workspace_file','canvas_id':'canvas-1','path':path})
        assert result.status==400,result.as_dict()
    # Windows symlinks may require developer mode; the inherited target walker
    # already tests reparse handling separately from these portable cases.


def test_existing_artifact_attachment_needs_no_workspace_scope(tmp_path):
    workspace,source,canvas,context,registry,request=setup(tmp_path)
    artifact=workspace.artifact_store.put_file(source,media_type='text/plain',producer='existing')
    request.pop('workspace_path')
    request.pop('expected_sha256')
    request['artifact_id']=artifact.artifact_id
    result=registry.invoke('canvases.manage',_context(),request)
    assert result.ok,result.as_dict()
    assert result.result['content_exposed_as_path'] is False
