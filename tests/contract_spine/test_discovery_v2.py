"""Unit tests for :mod:`agent_rocko.contract_spine.discovery`."""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from agent_rocko.contract_spine.discovery import SCHEMA_VERSION
from agent_rocko.contract_spine.discovery import MAX_DISCOVERY_RECORD_BYTES
from agent_rocko.contract_spine.discovery import DiscoveryValidationError
from agent_rocko.contract_spine.discovery import canonical_discovery_json
from agent_rocko.contract_spine.discovery import canonicalize_discovery_record
from agent_rocko.contract_spine.discovery import deterministic_record_name
from agent_rocko.contract_spine.discovery import publish_discovery_record
from agent_rocko.contract_spine.discovery import unpublish_discovery_record
from agent_rocko.contract_spine.discovery import validate_discovery_record
from agent_rocko.contract_spine.identity import BuildIdentity
from agent_rocko.contract_spine.identity import ServiceIdentity


DISCOVERY_SCHEMA_DIR = REPO_ROOT / "contracts" / "spine"
DISCOVERY_SCHEMA_PATH = DISCOVERY_SCHEMA_DIR / "discovery-v2.schema.json"
VALID_DISCOVERY_FIXTURE = (
    REPO_ROOT
    / "tests"
    / "contract_spine"
    / "fixtures"
    / "discovery-v2.valid.json"
)


def _load_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _collect_json_refs(node: object) -> set[str]:
    refs: set[str] = set()
    if isinstance(node, Mapping):
        if (ref := node.get("$ref")) and isinstance(ref, str):
            refs.add(ref)
        for value in node.values():
            refs.update(_collect_json_refs(value))
    elif isinstance(node, list):
        for item in node:
            refs.update(_collect_json_refs(item))
    return refs


def _ordered_issues(issues: tuple[str, ...]) -> list[str]:
    return sorted(set(issues))


def _clone_valid_discovery() -> dict:
    return copy.deepcopy(_load_json(VALID_DISCOVERY_FIXTURE))


class DiscoveryContractTests(unittest.TestCase):
    maxDiff = None

    def test_schema_files_load_and_local_references_resolve(self):
        schemas = {"discovery-v2.schema.json", "service-identity.schema.json", "build-identity.schema.json"}

        loaded = set[Path]()
        todo = [DISCOVERY_SCHEMA_PATH]
        while todo:
            schema_path = todo.pop()
            self.assertTrue(schema_path.exists(), f"schema file must exist: {schema_path}")
            if schema_path in loaded:
                continue
            loaded.add(schema_path)
            schema = _load_json(schema_path)
            for ref in _collect_json_refs(schema):
                if ref.startswith("#") or ref.startswith("http://") or ref.startswith("https://"):
                    continue
                target_name = ref.split("#", 1)[0]
                if not target_name:
                    continue
                target_path = (schema_path.parent / target_name).resolve()
                self.assertTrue(target_path.exists(), f"unresolved schema reference: {ref}")
                todo.append(target_path)

        loaded_names = {path.name for path in loaded}
        self.assertEqual(loaded_names, schemas)

    def test_discovery_canonical_output_is_byte_stable(self):
        valid_discovery = _clone_valid_discovery()

        shuffled = {
            "auth": valid_discovery["auth"],
            "instance_id": valid_discovery["instance_id"],
            "pid": valid_discovery["pid"],
            "schema_version": valid_discovery["schema_version"],
            "service": valid_discovery["service"],
            "build": valid_discovery["build"],
            "endpoints": valid_discovery["endpoints"],
        }

        first = canonical_discovery_json(shuffled)
        second = canonical_discovery_json(shuffled)
        self.assertEqual(first, second)

        canonical = json.loads(first)
        self.assertEqual(canonical["schema_version"], SCHEMA_VERSION)
        self.assertEqual(canonical["endpoints"][0]["scheme"], "http")
        self.assertEqual(canonical["endpoints"][1]["scheme"], "https")

        canonicalized = canonicalize_discovery_record(valid_discovery)
        expected_serialized = canonical_discovery_json(canonicalized)
        self.assertEqual(expected_serialized, first)

    def test_invalid_schema_versions_fail(self):
        invalid_schema = _clone_valid_discovery()
        invalid_schema["schema_version"] = 1
        issues = _ordered_issues(validate_discovery_record(invalid_schema))
        self.assertIn("$.schema_version: expected 2, got 1", issues)

        invalid_schema["schema_version"] = "2"
        issues = _ordered_issues(validate_discovery_record(invalid_schema))
        self.assertIn("$.schema_version: must be an integer", issues)

    def test_invalid_pids_fail(self):
        for pid in (0, -1, True):
            invalid_pid = _clone_valid_discovery()
            invalid_pid["pid"] = pid
            issues = _ordered_issues(validate_discovery_record(invalid_pid))
            if pid is True:
                self.assertIn("$.pid: must be an integer", issues)
            else:
                self.assertIn("$.pid: must be greater than zero", issues)

    def test_invalid_endpoint_roles_and_url_fields_fail(self):
        invalid_role = _clone_valid_discovery()
        invalid_role["endpoints"][0]["role"] = "frontend"
        issues = _ordered_issues(validate_discovery_record(invalid_role))
        self.assertIn(
            "$.endpoints[0].role: invalid role 'frontend', must be one of primary, loopback, wsl, lan",
            issues,
        )

        invalid_scheme = _clone_valid_discovery()
        invalid_scheme["endpoints"][1]["scheme"] = "ftp"
        issues = _ordered_issues(validate_discovery_record(invalid_scheme))
        self.assertIn(
            "$.endpoints[1].scheme: invalid value 'ftp', must be one of http, https",
            issues,
        )

    def test_missing_primary_and_duplicate_endpoint_roles_fail(self):
        missing_primary = _clone_valid_discovery()
        for endpoint in missing_primary["endpoints"]:
            endpoint["role"] = "loopback"
        issues = _ordered_issues(validate_discovery_record(missing_primary))
        self.assertIn("$.endpoints: at least one endpoint must be role 'primary'", issues)

        duplicate_roles = _clone_valid_discovery()
        duplicate_roles["endpoints"][1]["role"] = "primary"
        issues = _ordered_issues(validate_discovery_record(duplicate_roles))
        self.assertNotEqual(issues, [])

    def test_absolute_and_traversing_and_inline_token_files_fail(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            registry_directory = Path(temp_dir)
            for token_file, expected_issue in (
                ("/tmp/tokens/access.token", "$.auth.token_file: must be a relative path"),
                ("C:/windows/token", "$.auth.token_file: must be a relative path"),
                ("../outside/token", "$.auth.token_file: contains path traversal"),
            ):
                invalid_token = _clone_valid_discovery()
                invalid_token["auth"]["token_file"] = token_file
                issues = _ordered_issues(validate_discovery_record(invalid_token, registry_directory=registry_directory))
                self.assertIn(expected_issue, issues)

            inline_token = _clone_valid_discovery()
            inline_token["auth"] = {"token": "eyJhbGciOiJIUzI1NiJ9"}
            issues = _ordered_issues(validate_discovery_record(inline_token, registry_directory=registry_directory))
            self.assertIn("$.auth.token_file: is required", issues)

    def test_publish_discovery_record_is_atomic(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            registry_directory = Path(temp_dir)
            valid_discovery = _clone_valid_discovery()
            expected = deterministic_record_name(
                valid_discovery["service"]["service_id"],
                valid_discovery["build"]["build_id"],
                valid_discovery["instance_id"],
            )
            published = publish_discovery_record(registry_directory, valid_discovery)
            self.assertEqual(published.name, expected)
            self.assertTrue(published.exists())

            tmp_candidates = [p for p in registry_directory.iterdir() if p.name.startswith(".tmp-discovery-") and p.name.endswith(".json")]
            self.assertEqual(tmp_candidates, [])

    def test_unpublish_preserves_on_mismatch_and_removes_on_match(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            registry_directory = Path(temp_dir)
            payload = _clone_valid_discovery()
            published = publish_discovery_record(registry_directory, payload)
            self.assertTrue(published.exists())

            service = payload["service"]["service_id"]
            build_id = payload["build"]["build_id"]
            instance_id = payload["instance_id"]
            pid = payload["pid"]

            self.assertFalse(
                unpublish_discovery_record(
                    registry_directory,
                    ServiceIdentity(service),
                    {"service_id": service, "build_id": build_id},
                    "other-instance",
                    pid,
                )
            )
            self.assertTrue(published.exists())

            self.assertFalse(
                unpublish_discovery_record(
                    registry_directory,
                    ServiceIdentity(service),
                    BuildIdentity(service, build_id),
                    instance_id,
                    pid + 1,
                )
            )
            self.assertTrue(published.exists())

            removed = unpublish_discovery_record(
                registry_directory,
                ServiceIdentity(service),
                BuildIdentity(service, build_id),
                instance_id,
                pid,
            )
            self.assertTrue(removed)
            self.assertFalse(published.exists())

    def test_unpublish_rejects_oversized_record_without_removing_it(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            registry_directory = Path(temp_dir)
            payload = _clone_valid_discovery()
            published = publish_discovery_record(registry_directory, payload)
            published.write_bytes(b"x" * (MAX_DISCOVERY_RECORD_BYTES + 1))

            with self.assertRaises(DiscoveryValidationError):
                unpublish_discovery_record(
                    registry_directory,
                    payload["service"]["service_id"],
                    payload["build"]["build_id"],
                    payload["instance_id"],
                    payload["pid"],
                )

            self.assertTrue(published.exists())

    def test_unpublish_rejects_non_regular_record_without_removing_it(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            registry_directory = Path(temp_dir)
            payload = _clone_valid_discovery()
            record_name = deterministic_record_name(
                payload["service"]["service_id"],
                payload["build"]["build_id"],
                payload["instance_id"],
            )
            record_path = registry_directory / record_name
            record_path.mkdir()

            with self.assertRaises(DiscoveryValidationError):
                unpublish_discovery_record(
                    registry_directory,
                    payload["service"]["service_id"],
                    payload["build"]["build_id"],
                    payload["instance_id"],
                    payload["pid"],
                )

            self.assertTrue(record_path.is_dir())
