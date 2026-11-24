"""Real copy/Canvas/artifact/HTTP and browser-governance preview integration."""
from dataclasses import replace
import hashlib
import urllib.error
import urllib.request

import pytest

from agent_rocko.application_services import ApplicationPrincipal, build_application_service_registry
from agent_rocko.browser_control import BrowserControlRuntime, BrowserNavigationRejected, BrowserControlShutdownParticipant
from agent_rocko.canvas_application_services import build_canvas_application_service_bindings
from agent_rocko.canvas_preview import CanvasPreviewRuntime, PREVIEW_MEDIA_TYPE, preview_manifest
from .test_canvas_experiment_handoff import setup as copy_setup
from .test_browser_control import _FakeFactory, _FakeResourceBroker


def setup(tmp_path, *, hook=None):
    fabric, workspace, root, canvas, context, _, request = copy_setup(tmp_path)
    if hook:
        canvas.authorization_hook = hook
    html = b'<!doctype html><button id="play">Play</button><script src="game.js"></script>'
    js = b'document.querySelector("button").onclick=()=>document.title="Played";'
    for name, body in [('index.html', html), ('game.js', js)]:
        (root / name).write_bytes(body)
    files = [{'path': name, 'sha256': hashlib.sha256((root / name).read_bytes()).hexdigest()}
             for name in ('index.html', 'game.js')]
    factory = _FakeFactory()
    browser = BrowserControlRuntime(workspace.artifact_store, driver_factory=factory,
        resource_broker=_FakeResourceBroker(), owner_instance_id='fixture-preview')
    previews = CanvasPreviewRuntime(canvas, browser)
    services = build_application_service_registry(build_canvas_application_service_bindings(
        canvas, workspace=workspace, fabric=fabric, previews=previews))
    payload = {k: v for k, v in request.items() if k not in {'workspace_path', 'expected_sha256'}}
    payload.update(action='preview.publish', files=files, entrypoint='index.html')
    return workspace, root, canvas, context, browser, previews, services, payload, factory


def test_a_wrong_read_action_names_the_right_ones(tmp_path):
    _, _, _, context, _, _, services, _, _ = setup(tmp_path)
    refused = services.invoke('canvases.read', context, {'action': 'list'})
    assert not refused.ok and 'directory' in refused.error_message and 'snapshot' in refused.error_message


def test_named_publication_keeps_bundle_identity_layout_and_exact_replay(tmp_path):
    workspace, root, canvas, context, browser, previews, services, payload, _ = setup(tmp_path)
    try:
        named = services.invoke('canvases.manage', context, {**payload, 'label':'  Focus timer  '})
        assert named.ok, named.as_dict()
        first_id = named.result['artifact_id']
        snapshot = canvas.read('result', principal_id='user')
        original = next(node for node in snapshot.nodes if node.node_id == payload['node_id'])
        assert original.label == 'Focus timer'
        custom = {**original.as_dict(), 'label':'My timer', 'x':300, 'y':150, 'width':700, 'height':500}
        canvas.apply('result', expected_revision=snapshot.revision, expected_change_token=snapshot.change_token,
            command_id='user-placement', principal_id='user', upsert_nodes=[custom])
        replay = services.invoke('canvases.manage', context, {**payload, 'label':'  Focus timer  '})
        assert replay.ok and replay.result['replayed']
        snapshot = canvas.read('result', principal_id='user')
        assert next(n for n in snapshot.nodes if n.node_id == original.node_id).label == 'My timer'
        # A new name affects the node only; the immutable file bundle stays identical.
        other = services.invoke('canvases.manage', context, {**payload, 'label':'Another timer',
            'command_id':'named-other', 'node_id':'another-app', 'expected_revision':snapshot.revision,
            'expected_change_token':snapshot.change_token})
        assert other.ok and other.result['artifact_id'] == first_id
        # Updating a known artifact without a label retains its user presentation.
        snapshot = canvas.read('result', principal_id='user')
        (root/'index.html').write_bytes(b'<!doctype html><p>Updated timer</p>')
        files = [{**row, 'sha256':hashlib.sha256((root/row['path']).read_bytes()).hexdigest()} for row in payload['files']]
        updated = services.invoke('canvases.manage', context, {**payload, 'files':files,
            'command_id':'updated-app', 'expected_revision':snapshot.revision, 'expected_change_token':snapshot.change_token})
        assert updated.ok and updated.result['artifact_id'] != first_id
        kept = next(n for n in canvas.read('result', principal_id='user').nodes if n.node_id == original.node_id)
        assert (kept.label,kept.x,kept.y,kept.width,kept.height) == ('My timer',300,150,700,500)
        assert kept.reference_id == updated.result['artifact_id']
        assert not browser._sessions
    finally:
        previews.stop_all();browser.stop_all()


def test_reusing_unrelated_artifact_node_does_not_keep_its_description_or_provenance(tmp_path):
    workspace, _, canvas, context, browser, previews, services, payload, _ = setup(tmp_path)
    try:
        published = services.invoke('canvases.manage', context, payload)
        assert published.ok
        snapshot = canvas.read('result', principal_id='user')
        node = next(node for node in snapshot.nodes if node.node_id == payload['node_id'])
        unrelated = {**node.as_dict(), 'label':'Old image', 'annotation':'An unrelated image',
                     'provenance_labels':['image-import'], 'x':300}
        canvas.apply('result', expected_revision=snapshot.revision, expected_change_token=snapshot.change_token,
            command_id='unrelated-image', principal_id='user', upsert_nodes=[unrelated])
        snapshot = canvas.read('result', principal_id='user')
        result = services.invoke('canvases.manage', context, {**payload, 'command_id':'replace-image',
            'expected_revision':snapshot.revision, 'expected_change_token':snapshot.change_token})
        assert result.ok, result.as_dict()
        replaced = next(node for node in canvas.read('result', principal_id='user').nodes if node.node_id == payload['node_id'])
        assert replaced.label == 'Live app preview' and replaced.x == 24
        assert replaced.annotation != unrelated['annotation']
        assert set(replaced.provenance_labels) == {'workspace-copy','web-preview'}
    finally:
        previews.stop_all();browser.stop_all()


def test_pre_upgrade_publication_command_replays_after_presentation_preservation_is_added(tmp_path):
    workspace, _, canvas, context, browser, previews, services, payload, _ = setup(tmp_path)
    try:
        published = services.invoke('canvases.manage', context, payload)
        assert published.ok
        snapshot = canvas.read('result', principal_id='user')
        prototype = next(node for node in snapshot.nodes if node.node_id == payload['node_id']).as_dict()
        legacy_node = {**prototype, 'node_id':'legacy-app'}
        legacy = canvas.apply('result', expected_revision=snapshot.revision, expected_change_token=snapshot.change_token,
            command_id='legacy-command', principal_id='user', upsert_nodes=[legacy_node])
        replay = services.invoke('canvases.manage', context, {**payload, 'node_id':'legacy-app',
            'command_id':'legacy-command', 'expected_revision':snapshot.revision, 'expected_change_token':snapshot.change_token})
        assert replay.ok and replay.result['replayed'] and replay.result['revision'] == legacy.revision
    finally:
        previews.stop_all();browser.stop_all()


@pytest.mark.parametrize('label', ['', '   ', 'two\nlines', '\x00name', 'a'*121, '\U0001f43e'*70, 12])
def test_invalid_app_labels_have_no_publication_effect(tmp_path, label):
    workspace, _, canvas, context, browser, previews, services, payload, _ = setup(tmp_path)
    try:
        count = len(workspace.artifact_store.enumerate_manifests(limit=100))
        rejected = services.invoke('canvases.manage', context, {**payload, 'label':label})
        assert not rejected.ok and rejected.status in {400,409}
        assert canvas.read('result', principal_id='user').revision == 1
        assert len(workspace.artifact_store.enumerate_manifests(limit=100)) == count
        assert not browser._sessions
    finally:
        previews.stop_all();browser.stop_all()


def publish_and_open(tmp_path, **kwargs):
    values = setup(tmp_path, **kwargs)
    workspace, root, canvas, context, browser, previews, services, payload, factory = values
    published = services.invoke('canvases.manage', context, payload)
    assert published.ok, published.as_dict()
    artifact = published.result['artifact_id']
    opened = services.invoke('canvases.manage', context,
        {'action': 'preview.open', 'canvas_id': 'result', 'artifact_id': artifact})
    assert opened.ok, opened.as_dict()
    identity = {k: opened.result[k] for k in ('canvas_id', 'artifact_id', 'preview_id')}
    return values, identity


def test_bundle_snapshot_shared_browser_and_real_contained_http(tmp_path):
    values, identity = publish_and_open(tmp_path)
    workspace, root, canvas, context, browser, previews, services, payload, factory = values
    try:
        manifest = workspace.artifact_store.verify(identity['artifact_id'])
        assert manifest.media_type == PREVIEW_MEDIA_TYPE and len(manifest.parent_artifact_ids) == 2
        before = len(workspace.artifact_store.enumerate_manifests(limit=100))
        frame = services.invoke('canvases.read', context, {'action': 'preview.frame', **identity})
        assert frame.ok, frame.as_dict()
        assert frame.result['frame'].startswith('data:image/png;base64,')
        assert len(workspace.artifact_store.enumerate_manifests(limit=100)) == before
        url = factory.drivers[0].navigations[0][0]
        (root / 'index.html').write_bytes(b'changed live copy')
        with urllib.request.urlopen(url, timeout=3) as response:
            assert b'<button' in response.read()
            assert "connect-src 'none'" in response.headers['Content-Security-Policy']
            assert response.headers['X-Content-Type-Options'] == 'nosniff'
        for suffix in ('../finished.py', '%2e%2e/finished.py', 'missing.js', 'index.html?secret=1'):
            with pytest.raises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(url.rsplit('/', 1)[0] + '/' + suffix, timeout=3)
            assert error.value.code == 404
        selected = next(iter(browser._sessions.values()))
        assert browser.navigation_policy.private_origins == ()
        with pytest.raises(BrowserNavigationRejected):
            selected.preview_policy.validate('http://127.0.0.1:10190/', policy='private_exact')
        with pytest.raises(BrowserNavigationRejected):
            selected.preview_policy.validate('https://example.com/', policy='public')
        with pytest.raises(BrowserNavigationRejected):
            selected.preview_policy.validate_request_method('POST')
        observed = services.invoke('canvases.read', context, {'action': 'preview.view', **identity})
        assert observed.ok, observed.as_dict()
        ref = observed.result['snapshot']['nodes'][0]['ref']
        before = len(workspace.artifact_store.enumerate_manifests(limit=100))
        shared = services.invoke('canvases.read', context, {'action': 'preview.frame', **identity})
        assert shared.ok and shared.result['snapshot'] == observed.result['snapshot']
        assert len(workspace.artifact_store.enumerate_manifests(limit=100)) == before
        # The same ref still works after the UI watched; no semantic refresh.
        result = services.invoke('canvases.manage', context,
            {'action': 'preview.interact', **identity, 'interaction': 'click', 'ref': ref})
        assert result.ok, result.as_dict()
        assert len(factory.drivers[0].actions) == 1
        closed = services.invoke('canvases.manage', context, {'action': 'preview.close', **identity})
        assert closed.ok and closed.result['clean']
        assert not previews._sessions and factory.drivers[0].closed
        assert canvas.read('result', principal_id='user').revision == 2
    finally:
        previews.stop_all()
        assert BrowserControlShutdownParticipant(browser).stop()['clean']


def test_refusals_recheck_canvas_permission_before_browser_and_keep_other_sessions(tmp_path):
    values, identity = publish_and_open(tmp_path)
    _, _, canvas, context, browser, previews, services, _, factory = values
    try:
        foreign = replace(context, principal=ApplicationPrincipal.internal('intruder', context.principal.scopes))
        for capability, payload in [('canvases.read', {'action': 'preview.view'}),
                                    ('canvases.manage', {'action': 'preview.open'}),
                                    ('canvases.manage', {'action': 'preview.close'})]:
            result = services.invoke(capability, foreign, {**payload, **identity} if payload['action'] != 'preview.open'
                                     else {**payload, **{k: identity[k] for k in ('canvas_id', 'artifact_id')}})
            assert result.status == 403, result.as_dict()
        canvas.authorization_hook = lambda principal, permission, *owner: principal == 'user' and permission == 'read_content'
        denied = services.invoke('canvases.manage', context,
            {'action': 'preview.interact', **identity, 'interaction': 'click', 'ref': 'ref-unknown'})
        assert denied.status == 403, denied.as_dict()
        assert services.invoke('canvases.manage', context, {'action': 'preview.close', **identity}).status == 403
        assert not factory.drivers[0].closed
        # Read permission still permits observing, with no implicit control grant.
        assert services.invoke('canvases.read', context, {'action': 'preview.frame', **identity}).ok
    finally:
        previews.stop_all()
        browser.stop_all()


def test_stale_canvas_and_hash_cannot_publish_partial_bundle(tmp_path):
    workspace, root, canvas, context, browser, previews, services, payload, factory = setup(tmp_path)
    try:
        for changes in ({'expected_revision': 2}, {'files': [{'path': 'index.html', 'sha256': '0' * 64}]}):
            denied = services.invoke('canvases.manage', context, {**payload, **changes})
            assert denied.status == 409, denied.as_dict()
            assert canvas.read('result', principal_id='user').revision == 1
        assert not factory.drivers
        assert services.invoke('canvases.manage', context, payload).ok
        (root / 'index.html').unlink()
        replay = services.invoke('canvases.manage', context, payload)
        assert replay.ok and replay.result['replayed']
    finally:
        previews.stop_all()
        browser.stop_all()


@pytest.mark.parametrize('path', ['../app.html', '/app.html', 'x//app.html', 'app.exe', 'app.html?x', 'x/./app.html'])
def test_manifest_refuses_paths_without_any_file_or_browser_work(path):
    with pytest.raises(ValueError):
        preview_manifest({'experiment_id': 'copy', 'entrypoint': path,
                          'files': [{'path': path, 'sha256': '0' * 64}]})


def test_healthy_open_reuses_the_exact_shared_browser(tmp_path):
    values, identity = publish_and_open(tmp_path)
    _, _, _, context, browser, previews, services, _, factory = values
    try:
        opened = services.invoke('canvases.manage', context, {'action': 'preview.open',
            **{k: identity[k] for k in ('canvas_id', 'artifact_id')}})
        assert opened.ok and opened.result['preview_id'] == identity['preview_id']
        assert len(factory.drivers) == 1 and not factory.drivers[0].closed
    finally:
        assert previews.stop_all()['clean']
        assert browser.stop_all()['clean']


def test_closed_preview_reference_cannot_report_ready_during_lookup_race(tmp_path):
    values, _ = publish_and_open(tmp_path)
    _, _, _, _, browser, previews, _, _, _ = values
    selected = next(iter(previews._sessions.values()))
    try:
        previews._close(selected)
        assert previews._summary(selected)['state'] == 'closed'
        assert selected.session_id is None
    finally:
        assert previews.stop_all()['clean']
        assert browser.stop_all()['clean']


def test_start_progress_does_not_claim_ready_before_navigation_finishes(tmp_path):
    import threading
    values = setup(tmp_path)
    _, _, _, context, browser, previews, services, payload, _ = values
    published = services.invoke('canvases.manage', context, payload)
    assert published.ok
    artifact = published.result['artifact_id']
    entered, release = threading.Event(), threading.Event()
    original = browser.navigate
    result = []

    def blocked(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return original(*args, **kwargs)

    browser.navigate = blocked
    worker = threading.Thread(target=lambda: result.append(services.invoke('canvases.manage', context,
        {'action': 'preview.open', 'canvas_id': 'result', 'artifact_id': artifact})))
    worker.start()
    try:
        assert entered.wait(5)
        progress = previews.lookup(context, 'result', artifact)
        assert progress['state'] == 'starting'
        assert progress['stage'] == 'opening_app'
        assert progress['elapsed_ms'] >= 0
        release.set(); worker.join(timeout=5)
        assert not worker.is_alive() and result[0].ok
        assert result[0].result['state'] == result[0].result['stage'] == 'ready'
    finally:
        release.set(); worker.join(timeout=5)
        assert previews.stop_all()['clean']
        assert browser.stop_all()['clean']


def test_lost_browser_lookup_is_closed_and_open_replaces_only_its_stale_preview(tmp_path):
    values, identity = publish_and_open(tmp_path)
    _, _, _, context, browser, previews, services, _, factory = values
    selected = next(iter(previews._sessions.values()))
    try:
        browser.close_managed_preview(previews._browser_context(context, selected), session_id=selected.session_id)
        lookup = services.invoke('canvases.read', context, {'action': 'preview.lookup',
            **{k: identity[k] for k in ('canvas_id', 'artifact_id')}})
        assert lookup.ok and lookup.result['state'] == 'closed'
        opened = services.invoke('canvases.manage', context, {'action': 'preview.open',
            **{k: identity[k] for k in ('canvas_id', 'artifact_id')}})
        assert opened.ok, opened.as_dict()
        assert opened.result['preview_id'] != identity['preview_id']
        assert not selected.thread.is_alive() and factory.drivers[0].closed
        assert len(previews._sessions) == 1 and len(factory.drivers) == 2
        fresh = {k: opened.result[k] for k in ('canvas_id', 'artifact_id', 'preview_id')}
        assert services.invoke('canvases.read', context, {'action': 'preview.view', **fresh}).ok
    finally:
        assert previews.stop_all()['clean']
        assert browser.stop_all()['clean']


def test_open_does_not_replace_a_browser_with_unconfirmed_cleanup(tmp_path):
    from agent_rocko.browser_control import BrowserControlDriverFailure
    values, identity = publish_and_open(tmp_path)
    _, _, _, context, browser, previews, services, _, factory = values
    selected = next(iter(previews._sessions.values()))
    factory.drivers[0].close_clean = False
    try:
        with pytest.raises(BrowserControlDriverFailure):
            browser.close_managed_preview(previews._browser_context(context, selected), session_id=selected.session_id)
        opened = services.invoke('canvases.manage', context, {'action': 'preview.open',
            **{k: identity[k] for k in ('canvas_id', 'artifact_id')}})
        assert not opened.ok and opened.status == 502
        assert len(factory.drivers) == 1 and browser._orphans
    finally:
        for orphan in browser._orphans.values():
            orphan.browser_closed_cleanly = True
        assert browser.stop_all()['clean']
        assert previews.stop_all()['clean']


def test_expiry_and_stop_close_only_owned_preview_resources(tmp_path):
    values, identity = publish_and_open(tmp_path)
    _, _, _, context, browser, previews, services, _, factory = values
    selected = next(iter(previews._sessions.values()))
    selected.expires = 0
    result = services.invoke('canvases.read', context, {'action': 'preview.frame', **identity})
    assert result.status == 409
    assert not previews._sessions and factory.drivers[0].closed
    assert previews.stop_all()['clean']
    assert browser.stop_all()['clean']


def test_open_retires_an_expired_bundle_before_reusing_its_identity(tmp_path):
    values, identity = publish_and_open(tmp_path)
    _, _, _, context, browser, previews, services, _, factory = values
    try:
        next(iter(previews._sessions.values())).expires = 0
        opened = services.invoke('canvases.manage', context, {'action': 'preview.open',
            **{k: identity[k] for k in ('canvas_id', 'artifact_id')}})
        assert opened.ok, opened.as_dict()
        assert opened.result['preview_id'] != identity['preview_id']
        assert factory.drivers[0].closed and not factory.drivers[1].closed
        assert len(previews._sessions) == 1
    finally:
        previews.stop_all()
        browser.stop_all()


def test_missing_public_session_is_not_false_cleanup_when_a_browser_orphan_remains(tmp_path):
    values, identity = publish_and_open(tmp_path)
    _, _, _, context, browser, previews, services, _, factory = values
    factory.drivers[0].close_clean = False
    try:
        for _ in range(2):
            result = services.invoke('canvases.manage', context, {'action': 'preview.close', **identity})
            assert result.status == 502, result.as_dict()
            assert browser._orphans and previews._sessions
            assert not next(iter(previews._sessions.values())).thread.is_alive()
    finally:
        # The fake driver has no real child. Simulate the existing browser owner
        # completing cleanup, rather than teaching production to assume success.
        for orphan in browser._orphans.values():
            orphan.browser_closed_cleanly = True
        assert browser.stop_all()['clean']
        assert previews.stop_all()['clean']
