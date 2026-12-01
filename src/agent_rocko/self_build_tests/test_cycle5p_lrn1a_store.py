import inspect
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from agent_rocko import orchestrator_application_services as services
from agent_rocko.agent_skill_packages import AgentSkillPackageAuthority
from agent_rocko.learned_artifact_authority import LearnedArtifactAuthority
from agent_rocko.skill_candidate_inventory import archive_candidate, delete_candidate


def _context(**change):
    values = {"coordination_action": None, "operation_id": None, "mediated_tool_call": False,
              "principal": SimpleNamespace(principal_id="user/local")}
    values.update(change)
    return SimpleNamespace(**values)


class Lrn1a(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(self.temp.name)
        self.packages = AgentSkillPackageAuthority(root / "state", LearnedArtifactAuthority(root / "state"))
        folder = root / "src" / "demo-skill"
        folder.mkdir(parents=True)
        meta = {"owner_capsule_id": "rocko", "captured_by": "user", "status": "inert_candidate"}
        (folder / "SKILL.md").write_text("---\nname: demo-skill\ndescription: Demo\nmetadata: " + json.dumps(meta)
                                         + "\n---\n\nStep one.\n", encoding="utf-8")
        self.package, _ = self.packages.import_package(folder, allowed_root=root / "src", importer_id="user",
                                                       imported_at_ns=1, candidate_owner="rocko")
        self.ids = {"package_id": self.package.package_id,
                    "expected_package_sha256": self.package.package_manifest_sha256}

    def tearDown(self):
        self.temp.cleanup()

    def module(self):
        try:
            from agent_rocko import skill_candidate_qualification
        except ImportError as error:
            self.fail(str(error))
        return skill_candidate_qualification

    def propose(self, owner="rocko", **change):
        return self.module().propose_candidate(self.packages, owner, **{**self.ids, **change})

    def test_shadow_only_and_replay(self):
        first = self.propose()
        self.assertEqual((first["learned_status"], first["replayed"], first["activation_performed"]),
                         ("shadow", False, False))
        active = self.packages.learned_artifacts.resolve("skill", "demo-skill")
        self.assertEqual(active.artifact_id, "skill.demo-skill.absent")
        self.assertIsNone(self.packages.resolve_published("demo-skill"))
        self.assertTrue(self.propose()["replayed"])

    def test_refusals(self):
        with self.assertRaises(ValueError):
            self.propose(owner="other")
        with self.assertRaises(ValueError):
            self.propose(expected_package_sha256="0" * 64)
        archive_candidate(self.packages, "rocko", **self.ids)
        with self.assertRaises(ValueError):
            self.propose()

    def test_exact_fields_refuse_limit(self):
        exact = self.module().exact_request
        request = {"action": "propose_skill_candidate", "capsule_id": "rocko", **self.ids}
        exact(request)
        with self.assertRaises(ValueError):
            exact({**request, "limit": 1})

    def test_archive_cannot_interleave_with_send(self):
        self.module()
        original, seen = self.packages.load, []

        def load(package_id):
            probe = sqlite3.connect(self.packages.database_path, timeout=0, isolation_level=None)
            try:
                probe.execute("BEGIN IMMEDIATE")
                probe.execute("ROLLBACK")
                seen.append("open")
            except sqlite3.OperationalError:
                seen.append("locked")
            finally:
                probe.close()
            return original(package_id)

        self.packages.load = load
        self.propose()
        self.assertIn("locked", seen)
        self.assertNotIn("open", seen)
