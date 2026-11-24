"""Baby step 8 (W5, F10 round): the Components page's restart notice. The first-run projection carries restart_needed,
which contracts/product/optional-component-first-run.schema.json now allows as an optional boolean (its manifest pin
updated with it); the shipped client takes the projection with and without the key."""
import json
import subprocess
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

import agent_rocko.python_environment_use as use

SCHEMA = Path(__file__).resolve().parents[2] / "contracts/product/optional-component-first-run.schema.json"
CATALOG = {"components": [], "shared_dependency_groups": [],
           "python": {"version": "3.14.7", "installation_mode": "direct", "virtual_environment_policy": "none_by_default"}}
STATE = {"components": {}, "revision": 3, "catalog_changed": False}


def test_the_contract_takes_the_projection_with_restart_needed_true_and_false_and_refuses_another_type(monkeypatch):
    from agent_rocko import component_application_services as services
    validator = Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
    for value in (True, False):
        monkeypatch.setattr(use, "restart_needed", lambda environ=None, value=value: value)
        projection = services._first_run_projection(CATALOG, STATE, {})
        assert projection["restart_needed"] is value
        validator.validate(projection)
    assert not validator.is_valid({**projection, "restart_needed": "yes"})
    del projection["restart_needed"]
    validator.validate(projection)  # Optional: an older server's projection still passes.


def test_the_first_run_projection_says_whether_a_restart_is_needed(monkeypatch):
    from agent_rocko import component_application_services as services
    monkeypatch.setattr(use, "restart_needed", lambda environ=None: True)
    assert services._python_restart_needed() is True
    monkeypatch.setattr(use, "restart_needed", lambda environ=None: (_ for _ in ()).throw(OSError("x")))
    assert services._python_restart_needed() is False


CLIENT = """
  import assert from 'node:assert/strict';
  const { ComponentsClient } = await import(process.argv[1]);
  const projections = JSON.parse(process.argv[2]);
  const client = (value) => new ComponentsClient({ invoke: async () => value });
  assert.equal((await client(projections.needed).firstRun()).restart_needed, true);
  assert.equal((await client(projections.not_needed).firstRun()).restart_needed, false);
  const older = { ...projections.not_needed };
  delete older.restart_needed;
  assert.equal(Object.hasOwn(await client(older).firstRun(), "restart_needed"), false);
  await assert.rejects(client({ ...projections.needed, restart_needed: "yes" }).firstRun());
"""


def test_the_shipped_client_takes_the_servers_projection_with_and_without_restart_needed(monkeypatch):
    import shutil
    from agent_rocko import component_application_services as services
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed to run the shipped UI client")
    catalog = {"components": [], "shared_dependency_groups": [],
               "python": {"version": "3.14.7", "installation_mode": "direct",
                          "virtual_environment_policy": "none_by_default"}}
    state = {"components": {}, "revision": 3, "catalog_changed": False}
    projections = {}
    for name, value in (("needed", True), ("not_needed", False)):
        monkeypatch.setattr(use, "restart_needed", lambda environ=None, value=value: value)
        projections[name] = services._first_run_projection(catalog, state, {})
    ui = Path(services.__file__).resolve().parent / "ui/components-client.js"
    done = subprocess.run([node, "--input-type=module", "--eval", CLIENT, ui.as_uri(), json.dumps(projections)],
                          text=True, capture_output=True, timeout=30)
    assert done.returncode == 0, done.stderr


