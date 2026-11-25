"""Activation policy against the real built-in projection and Python set lock."""
import json
import os
from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from agent_rocko import python_environment as pe
from agent_rocko import python_environment_use as use
from agent_rocko import group_launch
from agent_rocko.optional_components import OptionalComponentStateAuthority


@pytest.fixture
def installation(tmp_path, monkeypatch):
    monkeypatch.setenv("AR_LOG_ROOT", str(tmp_path / "logs"))
    state = OptionalComponentStateAuthority(tmp_path / "state")
    environ = {"AR_COMPONENT_ROOT": str(tmp_path / "runtime")}
    activation = use.Activation(environ=environ, state=state.observe, build=Mock())
    monkeypatch.setattr(activation, "_turn", lambda cancelled: nullcontext())
    return state, activation, use.environments_root(environ)


def test_builtin_services_alone_do_not_fetch_uv_or_build_after_serving(installation, monkeypatch):
    state, activation, root = installation
    uv = Mock()
    monkeypatch.setattr(use, "uv_executable", uv)
    assert set(state.observe()["components"]) == {"tts.core", "omni.core"}

    follow = use.StartupFollow(lambda: activation)
    follow.start()
    follow.serving()
    follow._thread.join(5)
    assert follow.stop() == {"python_environment_follow_stopped": True}
    assert activation.run(state.observe) is None

    uv.assert_not_called()
    activation._build.assert_not_called()
    assert not root.parent.exists()
    assert not state.path.exists()


def test_an_explicitly_installed_component_keeps_its_groups_and_the_builtin_groups(installation, monkeypatch):
    state, activation, root = installation
    component = next(row for row in state.catalog["components"] if row["id"] == "tts.whisper")
    state.record_component_state(component["id"], status="installed", expected_revision=0,
                                 installed_ref=component["target"]["ref"],
                                 shared_dependency_groups=component["shared_dependency_groups"])
    uv = Mock(return_value=root.parent / "test-uv")
    monkeypatch.setattr(use, "uv_executable", uv)
    monkeypatch.setattr(use, "wheel_paths", Mock(return_value={}))
    monkeypatch.setattr(use, "_ar_site_packages", lambda: root.parent / "image-site-packages")

    def cancel():
        return False

    activation._build.return_value = {"environment": "selected", "reused": False, "seconds": 0}

    assert activation.run(state.observe, cancelled=cancel)["environment"] == "selected"
    uv.assert_called_once_with(activation.environ, cancel)
    activation._build.assert_called_once()
    args, kwargs = activation._build.call_args
    assert args[0] == root
    assert args[2] == ["python.accelerated-inference", "python.media-core", "python.service-core",
                       "python.speech-transcription"]
    assert kwargs["select"] is True and kwargs["cancelled"] is cancel


@pytest.mark.parametrize("groups", [["core", "python.media-core", "python.service-core"],
                                    ["core", "python.media-core", "python.vme-midi"]])
def test_startup_keeps_an_existing_selection_without_optional_components(installation, monkeypatch, groups):
    state, activation, root = installation
    uv = Mock()
    monkeypatch.setattr(use, "uv_executable", uv)
    lock_id, _ = pe.load_lock(use.set_lock_path(activation.environ))
    record = {"environment": pe.selection_name(lock_id, groups), "lock": lock_id, "groups": groups}
    folder = root / record["environment"]
    folder.mkdir(parents=True)
    selected = root / pe.SELECTED
    selected.write_text(json.dumps(record), encoding="utf-8")
    before = selected.read_bytes()
    # Collection uses Unix file locks; observe it separately from the build decision.
    collect = Mock()
    monkeypatch.setattr(activation, "_collect", collect)

    assert activation.follow() is None
    assert activation.run(state.observe) is None

    collect.assert_called_once()
    uv.assert_not_called()
    activation._build.assert_not_called()
    assert folder.is_dir() and selected.read_bytes() == before


def test_every_new_environment_includes_the_exact_everyday_closure():
    _ident, lock = pe.load_lock(use.set_lock_path())
    groups = pe.environment_groups(lock, ["python.vme-midi"])
    assert pe.EVERYDAY_GROUP in groups
    names = pe.selected_names(lock, groups)
    assert set(lock["groups"]["python.service-core"]) | {"pillow"} <= set(names)
    assert "opencv-python-headless" not in pe.selected_names(lock, [])


def test_retained_environment_yields_to_image_only_when_it_lacks_the_requested_packages(installation, monkeypatch):
    _state, activation, root = installation
    image_site = root.parent / "image-packages"
    (image_site / "PIL").mkdir(parents=True)
    monkeypatch.setattr(use.sysconfig, "get_path", lambda key: str(image_site))
    monkeypatch.setattr(use, "image_interpreter", lambda executable: True)
    monkeypatch.setattr(group_launch, "check", Mock())
    folder = root / ("a" * 32)
    (folder / "lib").mkdir(parents=True)
    (root / pe.SELECTED).write_text(json.dumps({"environment": folder.name}))
    argv = [use.IMAGE_PYTHON, "app.py"]
    assert use.launch_argv(argv, environ=activation.environ, required_packages=("PIL",)) == argv
    (folder / "lib/PIL").mkdir()
    assert use.launch_argv(argv, environ=activation.environ, required_packages=("PIL",))[4] == str(folder)


@pytest.mark.skipif(os.name != "posix", reason="Real collection uses Linux file locks")
@pytest.mark.parametrize("record", ["null", "{broken", "{}"])
def test_corrupt_selection_preserves_previous_environment_through_collection_and_repair(installation, monkeypatch, record):
    _state, activation, root = installation
    previous = root / ("a" * 32)
    previous.mkdir(parents=True)
    (previous / group_launch.CLAIM).touch()
    selection = root / pe.SELECTED
    selection.write_text(record)
    with pytest.raises(ValueError):
        pe.collect(root)
    assert previous.exists()

    monkeypatch.setattr(use, "uv_executable", Mock())
    monkeypatch.setattr(use, "wheel_paths", Mock(return_value={}))
    monkeypatch.setattr(use, "_ar_site_packages", Mock())

    def build(*args, **kwargs):
        selection.write_text(json.dumps({"environment": "b" * 32}))
        return {"environment": "b" * 32, "reused": False, "seconds": 0}

    activation._build.side_effect = build
    receipt = activation.follow()
    assert receipt is not None and receipt["environment"] == "b" * 32
    assert pe.selected(root)["environment"] == receipt["environment"]
    assert previous.exists()
