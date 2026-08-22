"""Unit tests for :mod:`agent_rocko.foundation_registry`.

These tests are intentionally local-only and exercise the public registry
validation API against in-memory fixtures and local filesystem fixtures.
"""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from agent_rocko.foundation_registry import FoundationRegistryValidationError
from agent_rocko.foundation_registry import load_foundation_registry
from agent_rocko.foundation_registry import validate_f0_registry


CANONICAL_SERVICES = ("tq", "omni", "tts", "video_maker")
REGISTRY_PATH = REPO_ROOT / "config" / "foundation" / "service-registry.json"


def _load_registry_fixture() -> dict:
    with REGISTRY_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _first_issue_code_paths(issues):
    return {(issue.path, issue.code) for issue in issues}


class FoundationRegistryTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.registry = _load_registry_fixture()

    def test_canonical_services_exactly_four(self):
        """Baseline fixture exposes only the canonical services."""
        issues = validate_f0_registry(self.registry)
        self.assertEqual(issues, ())

        service_keys = tuple(self.registry["services"].keys())
        self.assertEqual(len(service_keys), len(CANONICAL_SERVICES))
        self.assertEqual(set(service_keys), set(CANONICAL_SERVICES))

    def test_service_identities_and_resolved_ports_are_unique(self):
        services = self.registry["services"]

        identities = [service["identity"]["value"] for service in services.values()]
        self.assertEqual(len(identities), len(set(identities)))

        resolved_ports = []
        for service in services.values():
            preferred_port = service["preferred_port"]
            if preferred_port["resolution"]["status"] == "resolved":
                resolved_ports.append(preferred_port["value"])

        self.assertEqual(len(resolved_ports), len(set(resolved_ports)))

    def test_required_preferred_port_declaration(self):
        services = self.registry["services"]
        for service_key, service in services.items():
            with self.subTest(service_key=service_key):
                self.assertIn("preferred_port", service)
                preferred_port = service["preferred_port"]
                for required_field in ("value", "source", "resolution"):
                    self.assertIn(required_field, preferred_port)

        broken = copy.deepcopy(self.registry)
        del broken["services"]["tts"]["preferred_port"]
        issues = validate_f0_registry(broken)
        self.assertIn(("$.services.tts.preferred_port", "MISSING_FIELD"), _first_issue_code_paths(issues))

    def test_authoritative_plan_source_fields(self):
        services = self.registry["services"]
        for service_key, service in services.items():
            with self.subTest(service_key=service_key):
                authoritative = service["authoritative_plan_source"]
                self.assertIsInstance(authoritative, dict)
                self.assertEqual({"plan_path", "section"}.issubset(authoritative.keys()), True)
                self.assertIn("plan_path", authoritative)
                self.assertIn("section", authoritative)
                self.assertIsInstance(authoritative["plan_path"], str)
                self.assertIsInstance(authoritative["section"], str)
                self.assertNotEqual(authoritative["plan_path"], "")
                self.assertNotEqual(authoritative["section"], "")

    def test_typed_adapter_integration_mode(self):
        broken = copy.deepcopy(self.registry)
        broken["services"]["omni"]["integration_mode"]["value"] = "dynamic_proxy"
        issues = validate_f0_registry(broken)
        self.assertIn(
            ("$.services.omni.integration_mode.value", "INVALID_INTEGRATION_MODE"),
            _first_issue_code_paths(issues),
        )

    def test_preferred_port_boolean_is_type_mismatch(self):
        broken = copy.deepcopy(self.registry)
        broken["services"]["tq"]["preferred_port"]["value"] = True
        issues = validate_f0_registry(broken)
        self.assertIn(
            ("$.services.tq.preferred_port.value", "TYPE_MISMATCH"),
            _first_issue_code_paths(issues),
        )

    def test_preserved_runtime_isolation_policy(self):
        broken = copy.deepcopy(self.registry)
        broken["services"]["tts"]["isolation_policy"]["value"] = "ephemeral"
        issues = validate_f0_registry(broken)
        self.assertIn(
            ("$.services.tts.isolation_policy.value", "INVALID_ISOLATION_POLICY"),
            _first_issue_code_paths(issues),
        )

    def test_explicit_unresolved_preferred_port_values(self):
        unresolved_services = [
            service_key
            for service_key, service in self.registry["services"].items()
            if service["preferred_port"]["resolution"]["status"] == "unresolved"
        ]
        self.assertGreaterEqual(len(unresolved_services), 1)

        for service_key in unresolved_services:
            with self.subTest(service_key=service_key):
                self.assertIn("reason", self.registry["services"][service_key]["preferred_port"]["resolution"])
                self.assertNotEqual(
                    self.registry["services"][service_key]["preferred_port"]["resolution"]["reason"],
                    "",
                )

        broken = copy.deepcopy(self.registry)
        broken["services"]["tq"]["preferred_port"]["resolution"]["status"] = "unresolved"
        broken["services"]["tq"]["preferred_port"]["resolution"].pop("reason", None)
        issues = validate_f0_registry(broken)
        self.assertIn(
            ("$.services.tq.preferred_port.resolution.reason", "MISSING_FIELD"),
            _first_issue_code_paths(issues),
        )

    def test_strict_json_parsing_is_local(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            bad_path = Path(temp_dir) / "invalid-registry.json"
            bad_path.write_text('{"schema_version": "1.0.0",', encoding="utf-8")

            with self.assertRaises(json.JSONDecodeError):
                load_foundation_registry(bad_path)

    def test_representative_invalid_fixtures(self):
        missing_service = copy.deepcopy(self.registry)
        del missing_service["services"]["video_maker"]
        missing_issues = validate_f0_registry(missing_service)
        self.assertIn(("$.services", "MISSING_FIELD"), _first_issue_code_paths(missing_issues))

        duplicate_port = copy.deepcopy(self.registry)
        duplicate_port["services"]["tts"]["preferred_port"]["value"] = 10090
        duplicate_port["services"]["tts"]["preferred_port"]["resolution"]["status"] = "resolved"
        issues = validate_f0_registry(duplicate_port)
        self.assertIn(("$.services.tts.preferred_port.value", "DUPLICATE_PORT"), _first_issue_code_paths(issues))

        duplicate_identity = copy.deepcopy(self.registry)
        duplicate_identity["services"]["omni"]["identity"]["value"] = "tts"
        issues = validate_f0_registry(duplicate_identity)
        self.assertIn("DUPLICATE_IDENTITY", {issue.code for issue in issues})

        with tempfile.TemporaryDirectory() as temp_dir:
            missing_services = Path(temp_dir) / "missing-services.json"
            missing_services.write_text(
                json.dumps({"schema_version": "1.0.0", "services": {}}),
                encoding="utf-8",
            )
            with self.assertRaises(FoundationRegistryValidationError):
                load_foundation_registry(missing_services)
