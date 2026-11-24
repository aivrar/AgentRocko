"""Source235: a test reaches no live resource broker unless it turns one on with its own state."""
from agent_rocko.harness_bootstrap import global_resource_broker_enabled
from agent_rocko.speech_worker_resources import SpeechWorkerLaunch, configured_broker


def test_no_test_reaches_the_live_broker_by_default():
    assert not global_resource_broker_enabled() and configured_broker() is None
    assert SpeechWorkerLaunch.prepare("kokoro-" + "a" * 32, "cpu") is None  # The standalone path, no lease asked.
