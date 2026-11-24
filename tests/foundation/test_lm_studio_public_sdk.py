"""Lost acknowledgements retain uncertainty; owned SDK children always stop."""
import shutil
import json
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest

from agent_rocko.lm_studio_js_sdk import LMStudioJavaScriptSDK, PublicSDKError


def test_progress_burst_cannot_drop_the_final_result_behind_a_slow_durable_writer(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Requires a JavaScript interpreter")
    script = tmp_path / "progress.cjs"
    script.write_text("""process.stdin.once('data',()=>{
      console.log(JSON.stringify({event:'progress',value:0}));
      setTimeout(()=>{
        for(let n=1;n<=200;n++)console.log(JSON.stringify({event:'progress',value:n/200}));
        console.log(JSON.stringify({event:'result',sdk_version:'2.1.0',result:{done:true}}));
        process.stdin.destroy();
      },100);
    });""")
    sdk = LMStudioJavaScriptSDK(node=node)
    sdk.worker = script
    observed = []
    def slow_first_write(value):
        observed.append(value)
        if len(observed) == 1:
            time.sleep(1.3)
    try:
        assert sdk.call('load', 'http://127.0.0.1:1234', timeout=5, on_progress=slow_first_write) == {'done': True}
        assert observed and observed[-1] == 1
        assert not sdk._processes
    finally:
        sdk.stop()


@pytest.mark.parametrize("mode,uncertain", [("exit", True), ("refuse", False), ("invalid", True)])
def test_sdk_response_boundaries_and_cleanup(tmp_path, mode, uncertain):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Requires a JavaScript interpreter; exercised with packaged Node on Linux")
    script = tmp_path / "worker.cjs"
    scripts = {
        "exit": "process.stdin.once('data',()=>process.exit(2));",
        "refuse": "process.stdin.once('data',()=>{console.log(JSON.stringify({event:'error',no_effect:true,message:'refused before load'}));process.exit(0)});",
        "invalid": "process.stdin.once('data',()=>{console.log('not json');process.exit(0)});",
    }
    script.write_text(scripts[mode])
    sdk = LMStudioJavaScriptSDK(node=node)
    sdk.worker = script
    with pytest.raises(PublicSDKError) as caught:
        sdk.call("load", "http://127.0.0.1:1234", timeout=2)
    assert caught.value.dispatched is uncertain
    assert not sdk._processes
    assert sdk.stop() == {"stopped": True, "owned_helpers": 0}


def test_cancellation_kills_only_owned_helper_and_keeps_remote_effect_unknown(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Requires a JavaScript interpreter")
    script = tmp_path / "worker.cjs"
    script.write_text("process.stdin.once('data',()=>{console.log(JSON.stringify({event:'progress',value:.2}));setInterval(()=>{},1000)});")
    sdk = LMStudioJavaScriptSDK(node=node)
    sdk.worker = script
    cancel = threading.Event()
    with pytest.raises(PublicSDKError) as caught:
        sdk.call("load", "http://127.0.0.1:1234", timeout=4, cancellation=cancel,
                 on_progress=lambda _value: cancel.set())
    assert caught.value.dispatched is True and not sdk._processes
    sdk.stop()


def test_actual_sdk_worker_exits_on_parent_eof_while_server_is_unresponsive():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Requires a JavaScript interpreter")
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(3)
    entered, done = threading.Event(), threading.Event()
    def stalled_server():
        try:
            with listener.accept()[0] as connection:
                connection.settimeout(3)
                connection.recv(4096)
                entered.set()
                done.wait(4)
        finally:
            listener.close()
    server = threading.Thread(target=stalled_server)
    server.start()
    worker = Path(__file__).parents[2] / "src/agent_rocko/lm_studio_sdk_worker.cjs"
    process = subprocess.Popen([node, str(worker)], stdin=subprocess.PIPE,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        process.stdin.write((json.dumps({"operation": "inspect", "instance_id": "absent",
            "endpoint": f"http://127.0.0.1:{listener.getsockname()[1]}/"}) + "\n").encode())
        process.stdin.flush()
        assert entered.wait(3)
        assert process.poll() is None
        process.stdin.close()
        assert process.wait(timeout=3) == 2
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=3)
        done.set()
        server.join(4)
