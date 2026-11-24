"""The page's limit on the number of read actions accepts the list the server really sends (Source316a).

The page refuses a capabilities answer whose action list is longer than its limit, and then never learns who the main
agent is. The server's list grew past the old limit of 32 unnoticed. This compares the two numbers in the source files;
it does not run the page.
Special cases added: none."""
import re
from pathlib import Path

from agent_rocko.orchestrator_read_actions import ORCHESTRATOR_READ_ACTIONS

PAGE = Path(__file__).resolve().parents[2] / "src" / "agent_rocko" / "ui" / "orchestrator-client.js"


def test_the_page_limit_is_at_least_the_number_of_read_actions_the_server_lists():
    text = PAGE.read_text(encoding="utf-8")
    limits = re.findall(r"^const MAX_CAPABILITY_ACTIONS = (\d+);$", text, flags=re.MULTILINE)
    assert len(limits) == 1, "the page file sets the limit once"
    assert "value.length > MAX_CAPABILITY_ACTIONS" in text, "the limit is what the page checks the list against"
    assert len(ORCHESTRATOR_READ_ACTIONS) <= int(limits[0])
    assert len(set(ORCHESTRATOR_READ_ACTIONS)) == len(ORCHESTRATOR_READ_ACTIONS) and "capsule" in ORCHESTRATOR_READ_ACTIONS
