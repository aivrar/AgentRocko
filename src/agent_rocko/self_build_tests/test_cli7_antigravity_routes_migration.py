"""CLI7: pre-Antigravity cli-routes.json gains the built-in antigravity route on load."""

import json
from pathlib import Path
import tempfile
import unittest

from agent_rocko.gateway_cli_routes import GatewayCliRoutes, OLD_FIXED_DEFAULTS, default_routes


def _pre_antigravity_rows(*, bare):
    rows = [dict(row) for row in default_routes() if row["transport"] != "antigravity_cli"]
    if bare:
        for row in rows:
            for key, old in OLD_FIXED_DEFAULTS.items():
                if row[key] is None:
                    row[key] = old
    return rows


def _write_routes(root, document):
    path = Path(root) / "gateway" / "cli-routes.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _construct(root):
    try:
        return GatewayCliRoutes(root)
    except Exception as exc:
        raise AssertionError("GatewayCliRoutes construction failed: %s" % (exc,)) from None


def _has_antigravity_cli(gateway):
    rows = getattr(gateway, "_rows", None)
    if not isinstance(rows, list):
        return False
    return any(isinstance(row, dict) and row.get("id") == "antigravity"
               and row.get("transport") == "antigravity_cli" for row in rows)


class TestCli7AntigravityRoutesMigration(unittest.TestCase):
    def test_bare_list_gains_antigravity_route(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_routes(tmp, _pre_antigravity_rows(bare=True))
            before = path.read_bytes()
            gateway = _construct(tmp)
            self.assertEqual(path.read_bytes(), before)
            self.assertTrue(_has_antigravity_cli(gateway))

    def test_schema_version_2_gains_antigravity_route(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_routes(tmp, {"schema_version": 2, "routes": _pre_antigravity_rows(bare=False)})
            before = path.read_bytes()
            gateway = _construct(tmp)
            self.assertEqual(path.read_bytes(), before)
            self.assertTrue(_has_antigravity_cli(gateway))

    def test_schema_version_3_gains_antigravity_route(self):
        with tempfile.TemporaryDirectory() as tmp:
            document = {
                "schema_version": 3,
                "routes": _pre_antigravity_rows(bare=False),
                "pool": {"automatic": {"codex_cli": True}, "disabled": [], "edits": {},
                         "capacities": {}, "slots": {}},
            }
            path = _write_routes(tmp, document)
            before = path.read_bytes()
            gateway = _construct(tmp)
            self.assertEqual(path.read_bytes(), before)
            self.assertTrue(_has_antigravity_cli(gateway))

    def test_configure_removal_does_not_regain_antigravity(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write_routes(tmp, {"schema_version": 2, "routes": _pre_antigravity_rows(bare=False)})
            gateway = _construct(tmp)
            self.assertTrue(_has_antigravity_cli(gateway))
            manual = getattr(gateway, "_manual", None)
            if not isinstance(manual, list):
                self.fail("GatewayCliRoutes has no saved route list to configure")
            kept = [dict(row) for row in manual if isinstance(row, dict) and row.get("id") != "antigravity"]
            try:
                gateway.configure(kept)
            except Exception as exc:
                self.fail("configure() after removing antigravity failed: %s" % (exc,))
            reloaded = _construct(tmp)
            self.assertFalse(_has_antigravity_cli(reloaded))


def test_cli7_antigravity_routes_migration():
    TestCli7AntigravityRoutesMigration("test_bare_list_gains_antigravity_route").test_bare_list_gains_antigravity_route()
    TestCli7AntigravityRoutesMigration("test_schema_version_2_gains_antigravity_route").test_schema_version_2_gains_antigravity_route()
    TestCli7AntigravityRoutesMigration("test_schema_version_3_gains_antigravity_route").test_schema_version_3_gains_antigravity_route()
    TestCli7AntigravityRoutesMigration("test_configure_removal_does_not_regain_antigravity").test_configure_removal_does_not_regain_antigravity()
