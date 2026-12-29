import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import c10_bridge
import command_queue


class BridgeTest(unittest.TestCase):
    def test_initialisatie_maakt_een_doel_zonder_nepcommando(self):
        desired = c10_bridge.initialiseer_desired(
            {},
            {"statusVersion": 7, "rawChargeLimit": 94},
            {"slim": {"leap": True}, "limietHerstel": {"leap": 97}},
            "2026-12-29T12:00:00Z",
        )
        self.assertEqual(desired["desiredVersion"], 1)
        self.assertEqual(desired["target"]["goalSoc"], 97)
        self.assertEqual(desired["target"]["source"], "migration")
        self.assertEqual(desired["manual"], {})
        self.assertTrue(desired["slim"]["enabled"])

    def test_initialisatie_overschrijft_geen_actief_commando(self):
        with self.assertRaises(ValueError):
            c10_bridge.initialiseer_desired(
                {"manual": {"commandId": "actief"}},
                {},
                {"limietHerstel": {"leap": 97}},
                "2026-12-29T12:00:00Z",
            )

    def test_presentatie_scheidt_doel_en_ruwe_limiet(self):
        status = {"chargeLimit": 94, "rawChargeLimit": 94, "soc": 95}
        verhoogd = c10_bridge.presenteer_doel(status, 97, True)
        self.assertEqual(verhoogd["chargeLimit"], 97)
        self.assertEqual(verhoogd["rawChargeLimit"], 94)
        self.assertTrue(verhoogd["limietVerlaagd"])
        slim_uit = c10_bridge.presenteer_doel(status, 97, False)
        self.assertEqual(slim_uit["chargeLimit"], 94)
        self.assertFalse(slim_uit["limietVerlaagd"])

    def test_beslissing_gebruikt_doel_maar_bewaart_raw(self):
        status = c10_bridge.doel_voor_beslissing(
            {"chargeLimit": 94, "rawChargeLimit": 94},
            97,
        )
        self.assertEqual(status["chargeLimit"], 97)
        self.assertEqual(status["rawChargeLimit"], 94)

    def test_handmatig_actief_is_fail_closed_en_rondt_af(self):
        desired = {
            "desiredVersion": 2,
            "manual": {"commandId": "nieuw", "goalSoc": 97},
        }
        self.assertTrue(c10_bridge.handmatig_actief(desired, {}))
        self.assertTrue(c10_bridge.handmatig_actief(desired, {"completedDesiredVersion": 1}))
        self.assertFalse(c10_bridge.handmatig_actief(desired, {"completedDesiredVersion": 2}))
        self.assertFalse(c10_bridge.handmatig_actief(desired, {
            "lastCommandId": "nieuw",
            "commandStatus": "confirmed",
        }))
        self.assertTrue(c10_bridge.handmatig_actief(desired, {
            "lastCommandId": "nieuw",
            "commandStatus": "running",
        }))
        self.assertFalse(c10_bridge.handmatig_actief({"manual": {}}, {}))

    def test_slim_guard_blokkeert_vóór_een_oude_pending_check(self):
        with patch.object(c10_bridge, "handmatig_actief_uit_bestanden", return_value=True):
            with patch.object(command_queue, "heeft_pending_handmatig_commando") as pending:
                resultaat, melding = command_queue.voer_commando("leap", "cap-limit")
        self.assertIsNone(resultaat)
        self.assertIn("nieuw handmatig C10-doel actief", melding)
        pending.assert_not_called()

    def test_cli_initialiseert_alleen_het_doelbestand(self):
        with tempfile.TemporaryDirectory() as mapnaam:
            desired_file = Path(mapnaam) / "desired.json"
            actual_file = Path(mapnaam) / "actual.json"
            slim_file = Path(mapnaam) / "slim.json"
            actual_file.write_text('{"statusVersion": 7, "rawChargeLimit": 94}', encoding="utf-8")
            slim_file.write_text('{"slim": {"leap": true}, "limietHerstel": {"leap": 97}}', encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                resultaat = c10_bridge.main([
                    "init",
                    "--desired-file", str(desired_file),
                    "--actual-file", str(actual_file),
                    "--slim-state-file", str(slim_file),
                    "--requested-at", "2026-12-29T12:00:00Z",
                ])
            self.assertEqual(resultaat, 0)
            desired = json.loads(desired_file.read_text(encoding="utf-8"))
            self.assertEqual(desired["target"]["goalSoc"], 97)
            self.assertEqual(desired["manual"], {})


if __name__ == "__main__":
    unittest.main()
