"""Linux portable (phase 1): the AR payload folder also takes a safe absolute POSIX folder; Windows rules unchanged."""
from __future__ import annotations

import hashlib
import os

import pytest

from agent_rocko.harness_settings import payload_folder
from agent_rocko.payload_home import PayloadFile, PayloadHome, PayloadRefused


@pytest.mark.parametrize("value,expected", [
    ("/opt/app/config/product", "/opt/app/config/product"),
    ("/opt/app/config/product/", "/opt/app/config/product"),
    ("/home/helper/ar-payload", "/home/helper/ar-payload"),
    ("/home/helper/ar-payload///", "/home/helper/ar-payload"),
    ("/mnt/usb/ar-payload", "/mnt/usb/ar-payload"),
    ("/mnt/c/Users/helper/ar-payload", "/mnt/c/Users/helper/ar-payload"),
    ("/media/helper/USB/AR payload", "/media/helper/USB/AR payload"),
    ("/srv/ar", "/srv/ar"),
    ("/Users/helper/ar-payload", "/Users/helper/ar-payload"),
])
def test_safe_absolute_posix_folders_are_accepted(value, expected):
    assert payload_folder(value) == expected


@pytest.mark.parametrize("value", [
    "/", "//", "/etc", "/etc/passwd", "/ETC/x", "/proc/1", "/sys/fs", "/dev/shm", "/boot/x", "/root/payload",
    "/bin/x", "/sbin/x", "/lib/x", "/lib64/x", "/usr/local/share", "/var/lib/agent-rocko", "/run/x", "/tmp/payload",
    "/home", "/home/helper", "/home/helper/", "/Users/helper",
    "/mnt/c", "/mnt/c/Windows", "/mnt/D/Program Files/tool", "/mnt/c/Users/alice", "/mnt/c/Users/alice/AppData/x",
    "/home/helper/.ssh", "/home/helper/.ssh/keys", "/home/helper/.config/ar", "/opt/.aws/x", "/opt/x/.gnupg",
    "/home/helper/.claude/x", "/home/helper/.codex", "/opt/repo/.git/objects",
    "/opt/../etc", "/opt/./app", "/opt//app", "/opt/app\\x", "/opt/a\x00b", "/opt/a\nb", "/opt/a\x7fb",
    "/opt/" + "a" * 4096,
])
def test_unsafe_posix_folders_are_refused(value):
    with pytest.raises(ValueError, match="AR payload folder"):
        payload_folder(value)


@pytest.mark.parametrize("value,expected", [
    ("e:\\AR-payload", "E:\\AR-payload"),
    ("D:\\work\\payload", "D:\\work\\payload"),
])
def test_windows_folders_keep_their_rules(value, expected):
    assert payload_folder(value) == expected


@pytest.mark.parametrize("value", [
    "C:\\Windows\\x", "relative", "C:\\Users\\alice", "C:\\Users\\alice\\AppData\\x", "E:\\a\\..\\b", None, 7,
])
def test_windows_and_other_refusals_keep_the_windows_message(value):
    with pytest.raises(ValueError, match="must be a full Windows folder path that is not"):
        payload_folder(value)


def test_posix_environment_path_uses_payload_folder_validation():
    assert PayloadHome.from_environment(environ={"AR_PAYLOAD_FOLDER": "/mnt/c/Users/alice"}).folder is None


@pytest.mark.skipif(os.name != "posix", reason="Linux directory descriptors")
def test_payload_lookup_and_fetch_refuse_a_symlink_above_the_configured_folder(tmp_path):
    folder = tmp_path / "real" / "payload"
    item = PayloadFile("python-wheels/safe.whl", hashlib.sha256(b"data").hexdigest(), 4)
    file = folder / item.relative
    file.parent.mkdir(parents=True)
    file.write_bytes(b"data")
    linked = tmp_path / "linked"
    linked.symlink_to(folder.parent, target_is_directory=True)
    home = PayloadHome(tmp_path / "cache", folder=linked / "payload", address=None)

    assert home.locate(item) is None
    with pytest.raises(PayloadRefused, match="link"):
        home.fetch(item)
    with pytest.raises(PayloadRefused, match="link"):
        home._open_beneath(home.folder, (item.kind, item.name))
    assert not home.store_root.exists()
