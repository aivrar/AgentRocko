"""Source241: a test that touches the live AR state fails by name, and the touch never happens."""
import os
import sqlite3
import uuid

import pytest

pytestmark = pytest.mark.skipif(os.name != "posix", reason="the live state roots are distro paths")


def _probe(root):
    return f"{root}/fence-probe-{uuid.uuid4().hex}"


@pytest.mark.parametrize("event, root, action", [
    ("open", "/var/lib/agent-rocko", lambda path: open(path, "w")),
    ("open", "/var/lib/agent-rocko", lambda path: open(path, "rb")),
    ("sqlite3.connect", "/var/lib/agent-rocko", sqlite3.connect),
    ("os.mkdir", "/var/log/agent-rocko", os.mkdir),
    ("open", "/var/log/agent-rocko", lambda path: os.open(path, os.O_WRONLY | os.O_CREAT)),
    ("open", "/etc", lambda path: open(path.replace("/etc/", "/etc/agent-rocko-"), "w")),
])
def test_a_live_touch_is_refused_before_it_happens_and_recorded(_live_state_fence, event, root, action):
    path = _probe(root)
    with pytest.raises(PermissionError, match="live AR state"):
        action(path)
    touched = list(_live_state_fence["touched"])
    _live_state_fence["touched"].clear()  # This test checks the record itself; teardown would fail on it.
    assert len(touched) == 1 and touched[0][0] == event
    assert touched[0][1].startswith(root) and not os.path.exists(touched[0][1])


def test_a_rename_into_the_live_state_is_refused(tmp_path, _live_state_fence):
    source = tmp_path / "staged"
    source.write_text("x")
    with pytest.raises(PermissionError):
        os.replace(source, _probe("/var/lib/agent-rocko"))
    assert source.exists() and [event for event, _ in _live_state_fence["touched"]] == ["os.rename"]  # os.replace raises the os.rename audit event
    _live_state_fence["touched"].clear()


def test_code_that_swallows_the_error_still_leaves_the_record(_live_state_fence):
    def careless():
        try:
            os.listdir("/var/lib/agent-rocko")
        except Exception:
            return "fallback"
    assert careless() == "fallback"
    assert _live_state_fence["touched"] == [("os.listdir", "/var/lib/agent-rocko")]  # Teardown fails on this.
    _live_state_fence["touched"].clear()


def test_reading_installed_markers_and_using_tmp_path_are_allowed(tmp_path, _live_state_fence):
    for marker in ("/etc/agent-rocko-release", "/etc/agent-rocko-build-id"):
        try:
            with open(marker, "rb") as handle:
                handle.read(16)
        except FileNotFoundError:
            pass
    (tmp_path / "state").mkdir()
    sqlite3.connect(tmp_path / "state" / "x.sqlite3").close()
    assert _live_state_fence["touched"] == [] and _live_state_fence["armed"] is True


def test_each_test_gets_its_own_state_root():
    root = os.environ.get("AR_STATE_ROOT", "")
    assert root and not root.startswith(("/var/lib/agent-rocko", "/var/log/agent-rocko")) and os.path.isdir(root)


@pytest.mark.live_state
def test_a_test_that_needs_the_live_state_says_so(_live_state_fence):
    """Opted in: the fence stays out of the way (a missing file stays a missing file)."""
    assert _live_state_fence["armed"] is False
    with pytest.raises(FileNotFoundError):
        open(_probe("/var/lib/agent-rocko"), "rb")
