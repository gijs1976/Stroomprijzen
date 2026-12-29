#!/usr/bin/env python3
"""Acceptatietests voor de race tussen een handmatig doel en een oude slim-cap.

Alle auto- en GitHub-calls zijn gemockt. De tests oefenen de echte beslissings-,
commando- en publicatiehelpers; ze sturen geen commando's naar een auto.
"""

import os
import sys
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import slim_charging

fake_api = types.ModuleType("leapmotor_api")
fake_api.LeapmotorApiClient = object
with patch.dict(sys.modules, {"leapmotor_api": fake_api}):
    import leapmotor_command

import command_queue
import slim_publicatie

OUDE_LIMIET = 95
HANDMATIGE_LIMIET = 98
CAP_LIMIET = 90


def slim_beslissing():
    status = {
        "soc": CAP_LIMIET,
        "chargeLimit": OUDE_LIMIET,
        "rawChargeLimit": OUDE_LIMIET,
        "charging": False,
        "plugged": True,
        "thuis": True,
        "asleep": False,
        "driving": False,
        "limietVerlaagd": False,
    }
    state = {"slim": {"leap": True}, "minSoc": {"leap": 50}}
    nu = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
    return slim_charging.beslis("leap", status, state, [], nu)


class GoalVersusSlimAcceptanceTest(unittest.TestCase):
    def test_uitgangsscenario_vraagt_nog_steeds_om_een_cap(self):
        actie, _ = slim_beslissing()
        self.assertEqual(actie, "cap-limit")

    def test_pending_handmatig_doel_blokkeert_slim_dispatch(self):
        with (
            patch.object(command_queue, "heeft_pending_handmatig_commando", return_value=True),
            patch.object(command_queue, "_run_gh") as run_gh,
        ):
            resultaat, melding = command_queue.voer_commando("leap", "cap-limit", OUDE_LIMIET)

        self.assertIsNone(resultaat)
        self.assertIn("handmatig", melding.lower())
        run_gh.assert_not_called()

    def test_onbekende_pending_status_blokkeert_slim_dispatch_ook(self):
        with (
            patch.object(command_queue, "heeft_pending_handmatig_commando", return_value=None),
            patch.object(command_queue, "_run_gh") as run_gh,
        ):
            resultaat, melding = command_queue.voer_commando("leap", "cap-limit", OUDE_LIMIET)

        self.assertIsNone(resultaat)
        self.assertIn("onbekend", melding.lower())
        run_gh.assert_not_called()

    def test_pending_detectie_beschermt_ook_oude_en_handmatige_actions_runs(self):
        for titel in ("slimladen-123-oud", "Leapmotor commando", "slimladen-manual-leap-nieuw"):
            with self.subTest(titel=titel), patch.object(
                command_queue,
                "lijst_runs",
                return_value=[{"displayTitle": titel, "status": "queued"}],
            ):
                self.assertTrue(command_queue.heeft_pending_handmatig_commando("leap"))

        with patch.object(command_queue, "lijst_runs", return_value=[
            {"displayTitle": "slimladen-slim-leap-actief", "status": "in_progress"},
            {"displayTitle": "slimladen-manual-leap-klaar", "status": "completed"},
        ]):
            self.assertFalse(command_queue.heeft_pending_handmatig_commando("leap"))

    def test_slim_gebruikt_de_dezelfde_per_auto_workflow_als_de_browser(self):
        command_id = "slimladen-slim-leap-test"
        with (
            patch.object(command_queue, "heeft_pending_handmatig_commando", return_value=False),
            patch.object(command_queue, "nieuw_command_id", return_value=command_id),
            patch.object(command_queue, "wacht_op_run", return_value="123"),
            patch.object(command_queue, "_run_gh") as run_gh,
        ):
            run_gh.side_effect = [
                Mock(returncode=0, stdout="", stderr=""),
                Mock(returncode=0, stdout="run geslaagd", stderr=""),
            ]
            resultaat, _ = command_queue.voer_commando("leap", "cap-limit", OUDE_LIMIET)

        self.assertTrue(resultaat)
        dispatch = run_gh.call_args_list[0].args[0]
        watch = run_gh.call_args_list[1].args[0]
        self.assertEqual(dispatch[:2], ["workflow", "run"])
        self.assertIn("leapmotor-command.yml", dispatch)
        self.assertIn(f"clientId={command_id}", dispatch)
        self.assertIn("commandSource=slim", dispatch)
        self.assertIn(f"baseChargeLimit={OUDE_LIMIET}", dispatch)
        self.assertEqual(watch[:3], ["run", "watch", "123"])

    def test_tesla_slim_gebruikt_de_tesla_commandoworkflow(self):
        command_id = "slimladen-slim-tesla-test"
        with (
            patch.object(command_queue, "heeft_pending_handmatig_commando", return_value=False),
            patch.object(command_queue, "nieuw_command_id", return_value=command_id),
            patch.object(command_queue, "wacht_op_run", return_value="456"),
            patch.object(command_queue, "_run_gh") as run_gh,
        ):
            run_gh.side_effect = [
                Mock(returncode=0, stdout="", stderr=""),
                Mock(returncode=0, stdout="run geslaagd", stderr=""),
            ]
            resultaat, _ = command_queue.voer_commando("tesla", "charging-start")

        self.assertTrue(resultaat)
        dispatch = run_gh.call_args_list[0].args[0]
        self.assertIn("tesla-command.yml", dispatch)
        self.assertIn(f"clientId={command_id}", dispatch)
        self.assertIn("commandSource=slim", dispatch)

    def voer_cap_main_uit(self, pending, payload):
        client = Mock()
        client.get_vehicle_list.return_value = [types.SimpleNamespace(vin="test-vin")]
        with (
            patch.dict(os.environ, {
                "LEAPMOTOR_USERNAME": "test",
                "LEAPMOTOR_PASSWORD": "test",
                "LEAPMOTOR_PIN": "test",
                "ACTIE": "cap-limit",
                "PERCENTAGE": "",
                "BASE_CHARGE_LIMIT": str(OUDE_LIMIET),
                "COMMAND_ID": "slimladen-slim-leap-test",
            }),
            patch.object(leapmotor_command, "LeapmotorApiClient", return_value=client),
            patch.object(leapmotor_command, "heeft_pending_handmatig_commando", return_value=pending),
            patch.object(leapmotor_command, "verzamel_status", return_value=payload) as lees_status,
            patch.object(leapmotor_command, "schrijf_status"),
            patch.object(leapmotor_command, "zet_laadplan_met_retry") as zet_limiet,
            patch.object(leapmotor_command, "bewaar_herstel_limiet_eenmalig") as bewaar_herstel,
        ):
            resultaat = leapmotor_command.main()
        return resultaat, lees_status, zet_limiet, bewaar_herstel

    def test_pending_handmatig_doel_blokkeert_cap_in_de_commandoworkflow(self):
        resultaat, lees_status, zet_limiet, bewaar_herstel = self.voer_cap_main_uit(
            True,
            {"soc": 90, "rawChargeLimit": OUDE_LIMIET, "chargeLimit": OUDE_LIMIET},
        )

        self.assertEqual(resultaat, 0)
        lees_status.assert_not_called()
        zet_limiet.assert_not_called()
        bewaar_herstel.assert_not_called()

    def test_late_cap_na_handmatige_bevestiging_wordt_overgeslagen(self):
        resultaat, _, zet_limiet, bewaar_herstel = self.voer_cap_main_uit(
            False,
            {
                "soc": CAP_LIMIET,
                "rawChargeLimit": HANDMATIGE_LIMIET,
                "chargeLimit": HANDMATIGE_LIMIET,
                "limietVerlaagd": False,
            },
        )

        self.assertEqual(resultaat, 0)
        zet_limiet.assert_not_called()
        bewaar_herstel.assert_not_called()

    def test_cap_met_ongewijzigde_limiet_gaat_wel_door(self):
        resultaat, _, zet_limiet, bewaar_herstel = self.voer_cap_main_uit(
            False,
            {
                "soc": CAP_LIMIET,
                "rawChargeLimit": OUDE_LIMIET,
                "chargeLimit": OUDE_LIMIET,
                "charging": False,
                "limietVerlaagd": False,
            },
        )

        self.assertEqual(resultaat, 0)
        zet_limiet.assert_called_once()
        bewaar_herstel.assert_called_once()

    def test_slim_publicatie_bewaart_de_nieuwere_herstel_limiet(self):
        online = {"settingsTs": 20, "limietHerstel": {"leap": HANDMATIGE_LIMIET, "tesla": None}}
        lokaal = {"settingsTs": 10, "limietHerstel": {"leap": OUDE_LIMIET, "tesla": None}}

        samengevoegd = slim_publicatie.merge_voor_publicatie(online, lokaal)

        self.assertEqual(samengevoegd["limietHerstel"]["leap"], HANDMATIGE_LIMIET)
        self.assertEqual(samengevoegd["settingsTs"], 10)
        self.assertEqual(lokaal["limietHerstel"]["leap"], OUDE_LIMIET)

    def test_c10_workflow_accepteert_de_slim_cap_actie(self):
        workflow = (ROOT / ".github/workflows/leapmotor-command.yml").read_text(encoding="utf-8")
        self.assertIn("- cap-limit", workflow)
        self.assertIn("BASE_CHARGE_LIMIT: ${{ inputs.baseChargeLimit }}", workflow)

    def test_oude_slim_status_overschrijft_nieuwere_handmatige_status_niet(self):
        online = {
            "chargeLimit": HANDMATIGE_LIMIET,
            "rawChargeLimit": HANDMATIGE_LIMIET,
            "dataTimestamp": "2026-12-29T12:05:00+00:00",
        }
        lokaal = {
            "chargeLimit": OUDE_LIMIET,
            "rawChargeLimit": OUDE_LIMIET,
            "dataTimestamp": "2026-12-29T12:00:00+00:00",
        }

        samengevoegd = slim_publicatie.merge_status_voor_publicatie(online, lokaal)

        self.assertEqual(samengevoegd["chargeLimit"], HANDMATIGE_LIMIET)
        self.assertEqual(lokaal["chargeLimit"], OUDE_LIMIET)

    def test_nieuwere_slim_status_blijft_wel_publiceren(self):
        online = {"chargeLimit": OUDE_LIMIET, "dataTimestamp": "2026-12-29T12:00:00+00:00"}
        lokaal = {"chargeLimit": HANDMATIGE_LIMIET, "dataTimestamp": "2026-12-29T12:05:00+00:00"}

        samengevoegd = slim_publicatie.merge_status_voor_publicatie(online, lokaal)

        self.assertEqual(samengevoegd["chargeLimit"], HANDMATIGE_LIMIET)

    def test_slim_workflow_gebruikt_status_merge_voor_beide_autos(self):
        workflow = (ROOT / ".github/workflows/slim-charging.yml").read_text(encoding="utf-8")
        publicatie = workflow.split("- name: Publiceer status en instellingen", 1)[1]

        self.assertIn("slim_publicatie.py status leap-status.json", publicatie)
        self.assertIn("slim_publicatie.py status tesla-status.json", publicatie)


if __name__ == "__main__":
    unittest.main(verbosity=2)
