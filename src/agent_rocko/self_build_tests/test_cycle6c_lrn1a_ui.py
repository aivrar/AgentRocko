import unittest
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "ui"
GUARD = "if (version !== inventoryEpoch || disposed) { sendStatus.textContent = 'Inventory changed. Refresh before sending.'; return; }"
STALE = "finally { sending = false; if (version !== inventoryEpoch || disposed) { send.disabled = true; sendStatus.textContent = 'Inventory changed while sending. Refresh to see the result.'; } else send.disabled = !sendOk.checked; }"
CHANGE = "send.disabled = sending || !sendOk.checked || version !== inventoryEpoch || disposed;"


class Lrn1aUi(unittest.TestCase):
    def test_send_row_status(self):
        panel = (UI / "skill-candidate-panel.js").read_text(encoding="utf-8")
        start = panel.find("const send = node('button', 'Send '")
        self.assertGreaterEqual(start, 0)
        block = panel[start:panel.find("item.append(send, sendStatus);", start)]
        self.assertIn("sendStatus.textContent = 'Sending ' + row.name + ' to qualification...';", block)
        self.assertTrue(0 <= block.find(GUARD) < block.find("sending = true;"))
        self.assertIn(STALE, block)
        self.assertIn(CHANGE, block)
        self.assertEqual(block.count("sendStatus.textContent"), 5)
        self.assertNotIn("inventoryStatus", block)

    def test_client_wiring(self):
        client = (UI / "governance-client.js").read_text(encoding="utf-8")
        self.assertIn('  propose_skill_candidate: ["capsule_id", "package_id", "expected_package_sha256"],', client)
        self.assertIn("'delete_skill_candidate', 'propose_skill_candidate'].includes(action)", client)
