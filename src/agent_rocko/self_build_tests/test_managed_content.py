"""Guard managed content ownership across lean rootfs reconciliation."""

import copy
import tempfile
import unittest
from pathlib import Path

from agent_rocko.optional_components import (
    OptionalComponentStateAuthority,
    OptionalComponentStateError,
)


class ManagedContentTests(unittest.TestCase):
    def test_whisper_survives_lean_replay_and_rejects_rootfs_claim(self):
        with tempfile.TemporaryDirectory() as directory:
            state_root = Path(directory) / "state"
            authority = OptionalComponentStateAuthority(state_root)
            whisper = next(
                item for item in authority.catalog["components"]
                if item["id"] == "tts.whisper"
            )
            self.assertEqual(whisper["install_method"], "managed_content")
            initial = authority.record_component_state(
                whisper["id"],
                status="installed",
                expected_revision=authority.load()["revision"],
                installed_version=whisper["target"]["version"],
                installed_ref=whisper["target"]["ref"],
                shared_dependency_groups=whisper["shared_dependency_groups"],
                operation_id="packaged-whisper-install",
            )
            preserved = copy.deepcopy(initial["components"][whisper["id"]])
            lean = authority.reconcile_rootfs_projection(
                expected_revision=initial["revision"],
                operation_id="packaged-rootfs-lean",
                installed_component_ids=[],
                installed_dependency_group_ids=[],
            )
            self.assertEqual(lean["components"][whisper["id"]], preserved)

            authority = OptionalComponentStateAuthority(state_root)
            restarted = authority.load()
            self.assertEqual(restarted["revision"], lean["revision"])
            self.assertEqual(restarted["components"][whisper["id"]], preserved)
            replay = authority.reconcile_rootfs_projection(
                expected_revision=restarted["revision"],
                operation_id="packaged-rootfs-lean-replay",
                installed_component_ids=[],
                installed_dependency_group_ids=[],
            )
            self.assertEqual(replay["revision"], lean["revision"])
            self.assertEqual(replay["components"][whisper["id"]], preserved)

            before = copy.deepcopy(authority.load())
            with self.assertRaisesRegex(
                OptionalComponentStateError, "component is not rootfs managed"
            ):
                authority.reconcile_rootfs_projection(
                    expected_revision=before["revision"],
                    operation_id="packaged-invalid-rootfs-claim",
                    installed_component_ids=[whisper["id"]],
                    installed_dependency_group_ids=whisper["shared_dependency_groups"],
                )
            after = OptionalComponentStateAuthority(state_root).load()
            self.assertEqual(after, before)
            self.assertEqual(after["components"][whisper["id"]], preserved)


if __name__ == "__main__":
    unittest.main()
