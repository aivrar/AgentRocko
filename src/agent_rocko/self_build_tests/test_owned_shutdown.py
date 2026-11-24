"""Guard first-call reaping of locally owned Linux children."""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path

from agent_rocko.distro_containment import DistroProcessContainment


class OwnedShutdownTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux owned-child reaping")
    def test_first_stop_reaps_before_caller_wait(self):
        for method in ("stop_exact", "stop_all"):
            with self.subTest(method=method), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                containment = DistroProcessContainment(
                    root / "containment.sqlite3",
                    distro_instance_id="packaged-owned-shutdown",
                )
                process, record = containment.launch(
                    (sys.executable, "-c", "import time; time.sleep(60)"),
                    component_id="owned-child",
                    operation_id="owned-operation",
                    cwd=root,
                    observed_at_ns=max(time.time_ns(), 1),
                )
                try:
                    if method == "stop_exact":
                        terminal, survivor = containment.stop_exact(
                            record,
                            observed_at_ns=max(time.time_ns(), 1),
                            graceful_timeout_seconds=0.05,
                            force_timeout_seconds=1,
                        )
                        self.assertIsNotNone(terminal)
                        self.assertIsNone(survivor)
                    else:
                        terminal, survivors, cgroup_pids = containment.stop_all(
                            observed_at_ns=max(time.time_ns(), 1),
                            graceful_timeout_seconds=0.05,
                            force_timeout_seconds=1,
                        )
                        self.assertEqual(len(terminal), 1)
                        self.assertEqual(survivors, ())
                        self.assertEqual(cgroup_pids, ())
                    # No caller poll or wait may supply the missing reap.
                    self.assertIsNotNone(process.returncode)
                    self.assertFalse(Path(f"/proc/{process.pid}/stat").exists())
                    self.assertEqual(containment.active(), ())
                    self.assertEqual(containment._owned_processes, {})
                    self.assertEqual(containment._launch_slots, {})
                finally:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
                    finally:
                        process.wait(timeout=1)


if __name__ == "__main__":
    unittest.main()
