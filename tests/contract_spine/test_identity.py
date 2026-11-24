"""Unit tests for :mod:`agent_rocko.contract_spine.identity`."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from agent_rocko.contract_spine.identity import ALLOWED_SERVICE_IDS
from agent_rocko.contract_spine.identity import AGENT_ROCKO_SERVICE_ID
from agent_rocko.contract_spine.identity import DONOR_SERVICE_IDS
from agent_rocko.contract_spine.identity import BuildIdentity
from agent_rocko.contract_spine.identity import InstanceIdentity
from agent_rocko.contract_spine.identity import ServiceIdentity
from agent_rocko.contract_spine.identity import validate_build_identity
from agent_rocko.contract_spine.identity import validate_instance_identity
from agent_rocko.contract_spine.identity import validate_service_identity


CANONICAL_SERVICE_IDS = ("agent_rocko", "tq", "omni", "tts", "video_maker")


class IdentityContractTests(unittest.TestCase):
    maxDiff = None

    def test_product_and_donor_service_ids_validate_for_all_identity_shapes(self):
        self.assertEqual(AGENT_ROCKO_SERVICE_ID, "agent_rocko")
        self.assertEqual(DONOR_SERVICE_IDS, ("tq", "omni", "tts", "video_maker"))
        self.assertEqual(tuple(ALLOWED_SERVICE_IDS), CANONICAL_SERVICE_IDS)

        for service_id in CANONICAL_SERVICE_IDS:
            with self.subTest(service_id=service_id):
                service_payload = {"service_id": service_id}
                build_payload = {"service_id": service_id, "build_id": "build-001"}
                instance_payload = {
                    "service_id": service_id,
                    "build_id": "build-001",
                    "instance_id": "instance-001",
                }

                self.assertEqual(validate_service_identity(service_payload), ())
                self.assertEqual(validate_build_identity(build_payload), ())
                self.assertEqual(validate_instance_identity(instance_payload), ())

                self.assertIsInstance(ServiceIdentity(service_id), ServiceIdentity)
                self.assertIsInstance(BuildIdentity(service_id, "build-001"), BuildIdentity)
                self.assertIsInstance(
                    InstanceIdentity(service_id, "build-001", "instance-001"),
                    InstanceIdentity,
                )

    def test_identity_classes_are_distinct(self):
        service = ServiceIdentity("tq")
        build = BuildIdentity("tq", "build-001")
        instance = InstanceIdentity("tq", "build-001", "instance-001")

        self.assertNotEqual(type(service), type(build))
        self.assertNotEqual(type(service), type(instance))
        self.assertNotEqual(type(build), type(instance))

        self.assertNotIn("build_id", service.__dict__)
        self.assertNotIn("instance_id", build.__dict__)
        self.assertNotIn("instance_id", service.__dict__)

    def test_invalid_identities_fail(self):
        self.assertIn(
            "$.service_id: must be one of agent_rocko, tq, omni, tts, video_maker",
            validate_service_identity({"service_id": "invalid"}),
        )

        self.assertIn(
            "$.service_id: must be one of agent_rocko, tq, omni, tts, video_maker",
            validate_build_identity({"service_id": "invalid", "build_id": "build"}),
        )

        self.assertIn(
            "$.service_id: must be one of agent_rocko, tq, omni, tts, video_maker",
            validate_instance_identity(
                {
                    "service_id": "invalid",
                    "build_id": "build",
                    "instance_id": "instance",
                }
            ),
        )

        self.assertIn("$.build_id: unexpected field", validate_service_identity({"service_id": "tq", "build_id": "build"}))
        self.assertIn("$.service_id: is required", validate_build_identity({"build_id": "build"}))
        self.assertIn("$.instance_id: is required", validate_instance_identity({"service_id": "tq", "build_id": "build"}))
