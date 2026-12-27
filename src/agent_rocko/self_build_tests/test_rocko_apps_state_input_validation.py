"""Exercise built-in state tools against a temporary SQLite database."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agent_rocko import rocko_apps_host as apps


def _exercise(handler, properties, invalid, valid):
    check = unittest.TestCase()
    with TemporaryDirectory() as directory, patch.object(apps, "load_manifest_file") as load:
        host = apps.RockoAppsHost(Path(directory) / "apps")
        app_id = "state-probe"
        app_dir = host._app_dir(app_id)
        app_dir.mkdir(parents=True, exist_ok=True)
        (app_dir / "rocko-app.json").write_text("{}", encoding="utf-8")
        spec = load.return_value.tool_by_name.return_value
        spec.handler = handler
        spec.input_schema = {
            "type": "object",
            "properties": properties,
            "additionalProperties": False,
        }
        with patch.object(host, "_read_install_receipt", return_value={"enabled": True}):
            for arguments in invalid:
                with check.assertRaises(apps.RockoAppError) as caught:
                    host.invoke(app_id=app_id, tool="probe", arguments=arguments)
                check.assertEqual(caught.exception.code, "apps.invalid_arguments")
                check.assertEqual(caught.exception.status, 400)
                check.assertFalse((app_dir / "data" / "app.sqlite3").exists())
            response = host.invoke(app_id=app_id, tool="probe", arguments=valid)
            check.assertIs(response["ok"], True)
            check.assertEqual(response["result"], valid)


def test_state_get_rejects_unknown_arguments():
    _exercise("state.get", {}, [{"__qa_probe_unknown": True}], {})


def test_state_delete_rejects_unknown_arguments():
    _exercise("state.delete", {}, [{"__qa_probe_unknown": True}], {})


def test_state_put_validates_declared_properties():
    _exercise(
        "state.put",
        {"pinned_apps": {"type": "array", "items": {"type": "string"}}},
        [{"undeclared": True}, {"pinned_apps": "notes"}, {"pinned_apps": [42]}],
        {"pinned_apps": ["notes"]},
    )


def test_state_put_accepts_open_patches():
    _exercise("state.put", {}, [], {"layout": {"tabs": ["notes", None]}, "visible": True})
