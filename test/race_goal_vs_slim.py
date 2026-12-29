import copy
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import c10_goal
import command_queue
import slim_publicatie


T0 = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)


def iso(waarde):
    return waarde.isoformat()


def online():
    return {
        "statusVersion": 2,
        "chargeLimit": 97,
        "rawChargeLimit": 97,
        "soc": 95,
        "charging": False,
        "dataTimestamp": iso(T0 - timedelta(minutes=1)),
        "updatedAt": iso(T0 - timedelta(minutes=1)),
    }


class CapAdapter:
    def __init__(self, pre, final):
        self.pre = pre
        self.final = final
        self.commands = []

    def read_status(self):
        return copy.deepcopy(self.pre)

    def execute_command(self, manual, measurement):
        self.commands.append(copy.deepcopy(manual))
        return copy.deepcopy(self.final)


class CapAcceptanceTest(unittest.TestCase):
    def desired(self):
        return c10_goal.new_desired(
            {}, online(), "cap-1", None, iso(T0),
            action="cap-limit", cap_soc=94, base_charge_limit=97, source="slim",
        )

    def test_cap_met_ongewijzigde_basis_en_soc_gaat_wel_door(self):
        pre = {
            **online(),
            "dataTimestamp": iso(T0 + timedelta(seconds=1)),
            "updatedAt": iso(T0 + timedelta(seconds=1)),
        }
        final = {
            **pre,
            "chargeLimit": 94,
            "rawChargeLimit": 94,
            "dataTimestamp": iso(T0 + timedelta(seconds=2)),
            "updatedAt": iso(T0 + timedelta(seconds=2)),
        }
        adapter = CapAdapter(pre, final)
        running = Mock()
        actual, state = c10_goal.run_c10_goal(
            self.desired(), online(), adapter, "run-1", T0 + timedelta(seconds=3),
            running_publisher=running.publish,
        )
        self.assertEqual(state, "confirmed")
        self.assertEqual(actual["rawChargeLimit"], 94)
        self.assertEqual(len(adapter.commands), 1)
        running.publish.assert_called_once()

    def test_gewijzigde_basis_of_soc_blokkeert_de_cap_vóór_running(self):
        for overrides in ({"rawChargeLimit": 98, "chargeLimit": 98}, {"soc": 96}):
            with self.subTest(overrides=overrides):
                pre = {
                    **online(),
                    **overrides,
                    "dataTimestamp": iso(T0 + timedelta(seconds=1)),
                    "updatedAt": iso(T0 + timedelta(seconds=1)),
                }
                adapter = CapAdapter(pre, pre)
                running = Mock()
                actual, state = c10_goal.run_c10_goal(
                    self.desired(), online(), adapter, "run-1", T0 + timedelta(seconds=3),
                    running_publisher=running.publish,
                )
                self.assertEqual(state, "failed")
                self.assertEqual(actual["commandStatus"], "failed")
                self.assertEqual(actual["error"], "cap stale")
                self.assertEqual(adapter.commands, [])
                running.publish.assert_not_called()


class WorkflowAcceptanceTest(unittest.TestCase):
    def test_oude_c10_routes_zijn_weg_en_legacy_slim_is_tesla_only(self):
        workflows = ROOT / ".github" / "workflows"
        self.assertFalse((workflows / "leapmotor-command.yml").exists())
        self.assertFalse((workflows / "leapmotor-status.yml").exists())
        slim = (workflows / "slim-charging.yml").read_text(encoding="utf-8")
        self.assertNotIn("leapmotor", slim.lower())
        self.assertNotIn("leap-status.json", slim)
        self.assertNotIn("c10-driver.yml", slim)
        app = (ROOT / "js" / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("leapmotor-command.yml", app)
        self.assertIn("c10-desired.yml/dispatches", app)

    def test_tesla_gebruikt_nog_de_bestaande_commandoworkflow(self):
        dispatch = Mock(returncode=0, stdout="", stderr="")
        watch = Mock(returncode=0, stdout="ok", stderr="")
        with (
            patch.object(command_queue, "heeft_pending_handmatig_commando", return_value=False),
            patch.object(command_queue, "wacht_op_run", return_value="456"),
            patch.object(command_queue, "_run_gh", side_effect=[dispatch, watch]) as run,
        ):
            gelukt, _ = command_queue.voer_commando("tesla", "charging-start")
        self.assertTrue(gelukt)
        self.assertEqual(run.call_count, 2)
        self.assertIn("tesla-command.yml", run.call_args_list[0].args[0])


class PublicatieAcceptanceTest(unittest.TestCase):
    def test_publicatie_bewaart_de_nieuwere_herstel_limiet(self):
        online_state = {"settingsTs": 20, "limietHerstel": {"leap": 97, "tesla": None}}
        lokaal = {"settingsTs": 10, "limietHerstel": {"leap": 94, "tesla": None}}
        merged = slim_publicatie.merge_voor_publicatie(online_state, lokaal)
        self.assertEqual(merged["limietHerstel"]["leap"], 97)
        self.assertEqual(merged["settingsTs"], 10)

    def test_status_merge_laat_een_nieuwere_status_winnen(self):
        nieuwer = {"updatedAt": iso(T0 + timedelta(minutes=1)), "soc": 96}
        ouder = {"updatedAt": iso(T0), "soc": 95}
        self.assertEqual(
            slim_publicatie.merge_status_voor_publicatie(nieuwer, ouder),
            nieuwer,
        )
        self.assertEqual(
            slim_publicatie.merge_status_voor_publicatie(ouder, nieuwer),
            nieuwer,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
