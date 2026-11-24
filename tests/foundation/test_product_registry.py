"""Tests for the active Agent Rocko installed-product manifest."""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

import jsonschema


REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from agent_rocko.bounded_json import BoundedJsonError
from agent_rocko.bounded_json import DEFAULT_DURABLE_JSON_MAX_BYTES
from agent_rocko.product_registry import AGENT_ROCKO_SERVICE_ID
from agent_rocko.product_registry import DEFAULT_AGENT_ROCKO_PORT
from agent_rocko.product_registry import ProductManifestValidationError
from agent_rocko.product_registry import load_product_manifest
from agent_rocko.product_registry import validate_product_manifest


MANIFEST_PATH = REPO_ROOT / "config" / "product" / "agent-rocko.json"
SCHEMA_PATH = REPO_ROOT / "contracts" / "product" / "agent-rocko-product.schema.json"
MIGRATION_REGISTRY_PATH = (
    REPO_ROOT / "config" / "migration" / "f0-donor-service-registry.json"
)


def _load_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _issue_pairs(issues):
    return {(issue.path, issue.code) for issue in issues}


class ProductManifestTests(unittest.TestCase):
    maxDiff = None

    def setUp(self) -> None:
        self.manifest = _load_json(MANIFEST_PATH)

    def test_active_manifest_is_strict_and_schema_valid(self):
        self.assertEqual(validate_product_manifest(self.manifest), ())
        jsonschema.Draft202012Validator(_load_json(SCHEMA_PATH)).validate(self.manifest)
        self.assertEqual(load_product_manifest(), self.manifest)

    def test_manifest_declares_the_unified_linux_product(self):
        product = self.manifest["product"]
        python = product["distribution"]["python"]
        ingress = product["ingress"]

        self.assertEqual(product["service_id"], AGENT_ROCKO_SERVICE_ID)
        self.assertEqual(product["distribution"]["target_os"], "linux")
        self.assertEqual(python["ownership"], AGENT_ROCKO_SERVICE_ID)
        self.assertEqual(python["installation_mode"], "direct")
        self.assertEqual(python["virtual_environment_policy"], "none_by_default")
        self.assertEqual(python["canonical_version"], "3.14.7")
        self.assertEqual(python["qualification_status"], "qualified")
        self.assertEqual(ingress["port"], DEFAULT_AGENT_ROCKO_PORT)
        self.assertEqual(ingress["public_endpoint_count"], 1)
        self.assertEqual(ingress["implemented_protocols"], ["http"])
        self.assertEqual(ingress["planned_protocols"], ["websocket"])

    def test_donor_inventory_is_historical_and_not_active_configuration(self):
        donor_inventory = _load_json(MIGRATION_REGISTRY_PATH)
        self.assertEqual(
            set(donor_inventory["services"]),
            {"tq", "omni", "tts", "video_maker"},
        )
        active_text = MANIFEST_PATH.read_text(encoding="utf-8")
        self.assertNotIn("preserve_runtime", active_text)
        self.assertNotIn("native-windows", active_text)
        self.assertFalse((REPO_ROOT / "config" / "foundation" / "service-registry.json").exists())

    def test_wrong_product_identity_and_port_fail_closed(self):
        broken = copy.deepcopy(self.manifest)
        broken["product"]["service_id"] = "tq"
        broken["product"]["ingress"]["port"] = 10090
        issues = _issue_pairs(validate_product_manifest(broken))
        self.assertIn(("$.product.service_id", "INVALID_VALUE"), issues)
        self.assertIn(("$.product.ingress.port", "INVALID_VALUE"), issues)

    def test_boolean_port_is_not_an_integer(self):
        broken = copy.deepcopy(self.manifest)
        broken["product"]["ingress"]["port"] = True
        self.assertIn(
            ("$.product.ingress.port", "TYPE_MISMATCH"),
            _issue_pairs(validate_product_manifest(broken)),
        )

    def test_default_venv_or_unknown_donor_topology_is_rejected(self):
        broken = copy.deepcopy(self.manifest)
        broken["product"]["distribution"]["python"]["installation_mode"] = "venv"
        broken["services"] = {"tts": {"isolation_policy": "preserve_runtime"}}
        issues = _issue_pairs(validate_product_manifest(broken))
        self.assertIn(
            ("$.product.distribution.python.installation_mode", "INVALID_VALUE"),
            issues,
        )
        self.assertIn(("$.services", "UNKNOWN_FIELD"), issues)

    def test_qualified_python_requires_a_canonical_version(self):
        broken = copy.deepcopy(self.manifest)
        python = broken["product"]["distribution"]["python"]
        python["qualification_status"] = "qualified"
        python["canonical_version"] = None
        self.assertIn(
            (
                "$.product.distribution.python.canonical_version",
                "MISSING_QUALIFIED_VALUE",
            ),
            _issue_pairs(validate_product_manifest(broken)),
        )

    def test_missing_and_unknown_fields_are_reported_deterministically(self):
        broken = copy.deepcopy(self.manifest)
        del broken["product"]["display_name"]
        broken["product"]["unexpected"] = True
        issues = validate_product_manifest(broken)
        self.assertEqual(issues, tuple(sorted(issues, key=lambda i: (i.path, i.code, i.message))))
        pairs = _issue_pairs(issues)
        self.assertIn(("$.product.display_name", "MISSING_FIELD"), pairs)
        self.assertIn(("$.product.unexpected", "UNKNOWN_FIELD"), pairs)

    def test_strict_bounded_json_loading(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            duplicate = directory / "duplicate.json"
            duplicate.write_text(
                '{"schema_version":"2.0.0","schema_version":"2.0.0","product":{}}',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(BoundedJsonError, "duplicate JSON object key"):
                load_product_manifest(duplicate)

            oversized = directory / "oversized.json"
            oversized.write_bytes(b"{" + (b" " * DEFAULT_DURABLE_JSON_MAX_BYTES))
            with self.assertRaisesRegex(BoundedJsonError, "exceeds max_bytes"):
                load_product_manifest(oversized)

            malformed = directory / "malformed.json"
            malformed.write_text('{"schema_version":', encoding="utf-8")
            with self.assertRaises(json.JSONDecodeError):
                load_product_manifest(malformed)

    def test_loading_an_invalid_manifest_raises_typed_failure(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "bad.json"
            path.write_text(
                json.dumps({"schema_version": "2.0.0", "product": {}}),
                encoding="utf-8",
            )
            with self.assertRaises(ProductManifestValidationError):
                load_product_manifest(path)


if __name__ == "__main__":
    unittest.main()
