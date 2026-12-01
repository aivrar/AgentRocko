"""LD8: the self_model harness view reports the reasoning effort each loaded route runs at."""
from types import SimpleNamespace

from agent_rocko.orchestrator_fabric import route_reasoning_effort


def test_route_reasoning_effort_reads_adapter_then_delegate():
    # effort_sent wins over reasoning_effort.
    assert route_reasoning_effort(SimpleNamespace(effort_sent="high", reasoning_effort="low")) == "high"
    # The CLI's own default is shown as "default".
    assert route_reasoning_effort(SimpleNamespace(effort_sent="cli-default")) == "default"
    # Only reasoning_effort is known.
    assert route_reasoning_effort(SimpleNamespace(reasoning_effort="medium")) == "medium"
    assert route_reasoning_effort(SimpleNamespace(effort_sent=None, reasoning_effort="medium")) == "medium"
    # A wrapper with no effort of its own falls back to the adapter it wraps.
    wrapped = SimpleNamespace(effort_sent="xhigh")
    assert route_reasoning_effort(SimpleNamespace(delegate=wrapped)) == "xhigh"
    assert route_reasoning_effort(SimpleNamespace(delegate=SimpleNamespace(reasoning_effort="cli-default"))) == "default"
    # Nothing known anywhere.
    assert route_reasoning_effort(SimpleNamespace()) is None
    assert route_reasoning_effort(SimpleNamespace(delegate=None, effort_sent=None)) is None
    assert route_reasoning_effort(SimpleNamespace(delegate=SimpleNamespace())) is None
