"""Expose live focus as observation, while keeping dispatch's own focus checks."""
import pytest

from agent_rocko.browser_control import BrowserControlDriverFailure
from .test_browser_snapshot_visibility import page as page
from .test_browser_action_focus import driver_for, key


def focused_names(driver):
    return [node['name'] for node in driver.snapshot(include_text=False, max_nodes=64)['nodes']
            if node.get('focused') is True]


def test_snapshot_observes_page_search_shortcut_focus_without_another_focus_action(page):
    page.set_content('''<main aria-label="Workbench"><input aria-label="Search"></main><script>
      document.addEventListener('keydown',e=>{if(e.key==='/'){e.preventDefault();document.querySelector('input').focus();}});
      </script>''')
    driver = driver_for(page)
    driver.act(key(driver, 'Workbench'), 'press', {'key': '/'}, timeout_ms=2000)
    assert focused_names(driver) == ['Search']
    page.get_by_role('main').evaluate("el=>{el.tabIndex=-1;el.focus()}")
    assert focused_names(driver) == ['Workbench']


def test_snapshot_reports_deep_shadow_focus_and_does_not_expose_password_value(page):
    page.set_content('<div id="host"></div><input type="password" aria-label="Password" value="fixture-only-password">')
    page.evaluate('''host.attachShadow({mode:'open'}).innerHTML='<div id="nested"></div>';
      host.shadowRoot.querySelector('#nested').attachShadow({mode:'open'}).innerHTML='<input aria-label="Nested">';''')
    driver = driver_for(page)
    page.get_by_label('Nested').focus()
    assert focused_names(driver) == ['Nested']
    page.get_by_label('Password').focus()
    nodes = driver.snapshot(include_text=False, max_nodes=64)['nodes']
    password = next(node for node in nodes if node['name'] == 'Password')
    assert password['focused'] is True and password['value_present'] is True
    assert 'value' not in password
    assert [node['name'] for node in nodes if node.get('focused')] == ['Password']


@pytest.mark.parametrize('value', [True, 'true'])
def test_runtime_keeps_only_typed_focus_and_historical_snapshots_drop_it(tmp_path, value):
    from .test_browser_control import _runtime, _context, _FakeFactory
    from agent_rocko.browser_snapshots import BrowserSnapshotStore
    factory = _FakeFactory()
    runtime, context = _runtime(tmp_path, factory), _context()
    try:
        session = runtime.open_session(context, viewport=(800,600))['session_id']
        original = factory.drivers[0].snapshot
        def snapshot(**kwargs):
            raw = original(**kwargs)
            raw['nodes'][0]['focused'] = value
            return raw
        factory.drivers[0].snapshot = snapshot
        if value == 'true':
            with pytest.raises(BrowserControlDriverFailure, match='boolean'):
                runtime.snapshot(context, session_id=session, include_text=True,
                                 max_nodes=16, max_text_bytes=1000, timeout_seconds=2)
        else:
            result = runtime.snapshot(context, session_id=session, include_text=True,
                                      max_nodes=16, max_text_bytes=1000, timeout_seconds=2)
            assert result['nodes'][0]['focused'] is True
            saved = BrowserSnapshotStore(runtime.artifact_store).save('fixture', result, 'Historical')
            assert all('focused' not in node for node in saved['snapshot']['nodes'])
    finally:
        assert runtime.stop_all()['clean']


def test_truncated_observation_retains_flags_and_hash_is_independent_of_hash_seed():
    import os
    from pathlib import Path
    import subprocess
    import sys
    script = '''import sys,json
sys.path.insert(0,sys.argv[1])
from agent_rocko.browser_control import _WorkerState,_normalize_snapshot
state=_WorkerState(driver=None)
raw={'nodes':[{'handle_key':'k_0123456789abcdef_1','role':'button','kind':'interactive',
              'name':'x'*200,'disabled':True,'focused':True}],
     'url':'https://preview.test/','title':'Fixture','viewport':{'width':800,'height':600}}
result=_normalize_snapshot(state,raw,max_nodes=16,max_text_bytes=24)
assert result['truncated'] and result['nodes'][0]['disabled'] is True and result['nodes'][0]['focused'] is True
print(json.dumps({'nodes':result['nodes'],'hash':result['snapshot_sha256']},sort_keys=True))
'''
    outputs = []
    source = str(Path(__file__).resolve().parents[2]/'src')
    for seed in ('0','1'):
        completed = subprocess.run([sys.executable,'-I','-B','-c',script,source],
                                   env={**os.environ,'PYTHONHASHSEED':seed},capture_output=True,text=True,timeout=10)
        assert completed.returncode == 0, completed.stderr
        outputs.append(completed.stdout)
    assert outputs[0] == outputs[1]
