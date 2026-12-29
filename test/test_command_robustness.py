import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, mock_open, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

fake_api = types.ModuleType("leapmotor_api")
fake_api.LeapmotorApiClient = object
with patch.dict(sys.modules, {"leapmotor_api": fake_api}):
    import leapmotor_command
    import leapmotor_status

import slim_charging
import tesla_command
import tesla_status
import tesla_token


class CredentialsFailureTest(unittest.TestCase):
    def test_leapmotor_command_zonder_credentials_geeft_fout(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(leapmotor_command.main(), 1)

    def test_leapmotor_status_zonder_credentials_geeft_fout(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(leapmotor_status.main(), 1)

    def test_tesla_status_zonder_sessie_geeft_fout(self):
        with (
            patch.object(tesla_status, "sessie_uit_bestanden", return_value=None),
            patch.object(tesla_status, "acquire", return_value=None),
        ):
            self.assertEqual(tesla_status.main(), 1)

    def test_tesla_token_zonder_sessie_geeft_fout(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(tesla_token, "acquire", return_value=None),
        ):
            self.assertEqual(tesla_token.main(), 1)


class LeapmotorConfirmationTest(unittest.TestCase):
    def voer_main_uit(self, actie, bevestigd):
        client = Mock()
        client.get_vehicle_list.return_value = [types.SimpleNamespace(vin="test-vin")]
        client.start_charging.return_value = {}
        omgeving = {
            "LEAPMOTOR_USERNAME": "test",
            "LEAPMOTOR_PASSWORD": "test",
            "LEAPMOTOR_PIN": "test",
            "ACTIE": actie,
            "PERCENTAGE": "95" if actie == "set-charging-limit" else "",
        }
        with (
            patch.dict(os.environ, omgeving, clear=True),
            patch.object(leapmotor_command, "LeapmotorApiClient", return_value=client),
            patch.object(leapmotor_command, "zet_laadplan", return_value={}),
            patch.object(leapmotor_command, "pak_herstel_limiet", return_value=None),
            patch.object(leapmotor_command, "lees_en_schrijf_status", return_value=bevestigd),
            patch.object(leapmotor_command, "bewaar_herstel_limiet") as bewaar,
        ):
            resultaat = leapmotor_command.main()
        return resultaat, bewaar

    def test_niet_bevestigde_limiet_geeft_fout_en_bewaart_geen_herstel(self):
        resultaat, bewaar = self.voer_main_uit("set-charging-limit", False)
        self.assertEqual(resultaat, 1)
        bewaar.assert_not_called()

    def test_bevestigde_limiet_bewaart_herstel(self):
        resultaat, bewaar = self.voer_main_uit("set-charging-limit", True)
        self.assertEqual(resultaat, 0)
        bewaar.assert_called_once_with(95)

    def test_niet_bevestigde_start_geeft_fout(self):
        resultaat, _ = self.voer_main_uit("charging-start", False)
        self.assertEqual(resultaat, 1)

    def test_bevestigde_start_blijft_succes(self):
        resultaat, _ = self.voer_main_uit("charging-start", True)
        self.assertEqual(resultaat, 0)

    def test_raw_limiet_bevestigt_en_verwijdert_oude_capmarkering(self):
        payload = {"rawChargeLimit": 95, "chargeLimit": 90, "limietVerlaagd": True}
        with (
            patch.object(leapmotor_command, "verzamel_status", return_value=payload),
            patch.object(leapmotor_command, "schrijf_status") as schrijf,
        ):
            bevestigd = leapmotor_command.lees_en_schrijf_status(
                Mock(), Mock(), "set-charging-limit", "95", timeout=0
            )
        self.assertTrue(bevestigd)
        geschreven = schrijf.call_args.args[0]
        self.assertEqual(geschreven["chargeLimit"], 95)
        self.assertNotIn("limietVerlaagd", geschreven)

    def test_niet_bevestigde_raw_limiet_blijft_fout(self):
        payload = {"rawChargeLimit": 90, "chargeLimit": 90}
        with (
            patch.object(leapmotor_command, "verzamel_status", return_value=payload),
            patch.object(leapmotor_command, "schrijf_status") as schrijf,
        ):
            bevestigd = leapmotor_command.lees_en_schrijf_status(
                Mock(), Mock(), "set-charging-limit", "95", timeout=0
            )
        self.assertFalse(bevestigd)
        self.assertEqual(schrijf.call_args.args[0]["chargeLimit"], 90)

    def test_echte_statusmapping_bevestigt_handmatige_limiet_onder_herstelweergave(self):
        vehicle = types.SimpleNamespace(vin="test-vin", car_type="C10")
        status = types.SimpleNamespace(
            battery=types.SimpleNamespace(soc=100),
            collect_time=None,
            driving=None,
            location=None,
        )
        client = Mock()
        client.get_vehicle_status.return_value = status
        client.get_charge_schedule.return_value = {"chargesoc": 90, "percent": 90}
        client.get_vehicle_raw_status.return_value = {}
        with (
            patch.object(leapmotor_status, "herstel_limiet_uit_state", return_value=100),
            patch.object(leapmotor_status, "is_thuis", return_value=True),
            patch.object(leapmotor_status.thuis_check, "thuis_punt", return_value=None),
        ):
            payload = leapmotor_status.verzamel_status(client, vehicle)

        self.assertEqual(payload["chargeLimit"], 100)
        self.assertTrue(payload["limietVerlaagd"])
        with (
            patch.object(leapmotor_command, "verzamel_status", return_value=payload),
            patch.object(leapmotor_command, "schrijf_status") as schrijf,
        ):
            bevestigd = leapmotor_command.lees_en_schrijf_status(
                Mock(), Mock(), "set-charging-limit", "90", timeout=0
            )

        self.assertTrue(bevestigd)
        geschreven = schrijf.call_args.args[0]
        self.assertEqual(geschreven["rawChargeLimit"], 90)
        self.assertEqual(geschreven["chargeLimit"], 90)
        self.assertNotIn("limietVerlaagd", geschreven)


class TeslaConfirmationTest(unittest.TestCase):
    def voer_status_uit(self, limiet):
        status_json = {"chargeLimit": limiet, "soc": 50, "charging": False}
        with (
            patch.object(
                tesla_command,
                "lees_voertuigdata",
                return_value=(200, {"response": {"charge_state": {}}}),
            ),
            patch.object(tesla_command, "build_status", return_value=status_json),
            patch.object(tesla_command, "BEVESTIG_TIMEOUT", 0),
            patch("builtins.open", mock_open(read_data='{"vehicle":"Tesla","vin":"test-vin"}')),
        ):
            return tesla_command.schrijf_status_na_commando(
                "token", "id", "set-charging-limit", "95"
            )

    def test_bevestigde_tesla_limiet_geeft_succes(self):
        self.assertTrue(self.voer_status_uit(95))

    def test_niet_bevestigde_tesla_limiet_geeft_fout(self):
        self.assertFalse(self.voer_status_uit(90))

    def voer_main_uit(self, actie, status_bevestigd):
        with (
            patch.dict(os.environ, {"ACTIE": actie, "PERCENTAGE": "95"}, clear=True),
            patch.object(
                tesla_command,
                "read_file",
                side_effect=lambda name: {
                    "tesla-token.txt": "token",
                    "tesla-id.txt": "id",
                }.get(name, ""),
            ),
            patch.object(
                tesla_command,
                "verstuur_met_wake",
                return_value=(200, {"response": {"result": True, "reason": "ok"}}),
            ),
            patch.object(tesla_command, "wake_and_wait", return_value=True),
            patch.object(tesla_command, "wacht_tot_laden", return_value=True),
            patch.object(
                tesla_command,
                "schrijf_status_na_commando",
                return_value=status_bevestigd,
            ),
        ):
            return tesla_command.main()

    def test_niet_bevestigde_tesla_limiet_main_geeft_fout(self):
        self.assertEqual(self.voer_main_uit("set-charging-limit", False), 1)

    def test_bevestigde_tesla_limiet_main_blijft_succes(self):
        self.assertEqual(self.voer_main_uit("set-charging-limit", True), 0)

    def test_tesla_wake_zonder_status_geeft_fout(self):
        self.assertEqual(self.voer_main_uit("wake", False), 1)

    def test_tesla_start_zonder_statusbevestiging_geeft_fout(self):
        self.assertEqual(self.voer_main_uit("charging-start", False), 1)


class SlimStatusFailureTest(unittest.TestCase):
    def test_statusfout_geeft_geen_oude_status_voor_beslissing(self):
        resultaat = subprocess.CompletedProcess(
            args=["status"], returncode=1, stdout="", stderr="fout"
        )
        with (
            patch.object(slim_charging.subprocess, "run", return_value=resultaat),
            patch.object(slim_charging, "load_json") as load,
        ):
            self.assertIsNone(slim_charging.ververs_status("leap"))
            load.assert_not_called()

    def test_statustimeout_geeft_geen_oude_status_voor_beslissing(self):
        with (
            patch.object(
                slim_charging.subprocess,
                "run",
                side_effect=subprocess.TimeoutExpired(cmd="status", timeout=180),
            ),
            patch.object(slim_charging, "load_json") as load,
        ):
            self.assertIsNone(slim_charging.ververs_status("leap"))
            load.assert_not_called()

    def test_geslaagde_status_leest_nieuwe_json(self):
        resultaat = subprocess.CompletedProcess(
            args=["status"], returncode=0, stdout="", stderr=""
        )
        with (
            patch.object(slim_charging.subprocess, "run", return_value=resultaat),
            patch.object(slim_charging, "load_json", return_value={"soc": 60}),
        ):
            self.assertEqual(slim_charging.ververs_status("leap"), {"soc": 60})


class SlimMainFailureTest(unittest.TestCase):
    def voer_main_uit(self, status, commando_resultaat=(True, "ok"), slim=True):
        with tempfile.TemporaryDirectory() as map_naam:
            state_pad = Path(map_naam) / "slim-state.json"
            state_pad.write_text(
                json.dumps({"slim": {"leap": slim, "tesla": False}}),
                encoding="utf-8",
            )
            with (
                patch.object(slim_charging, "STATE_FILE", str(state_pad)),
                patch.object(slim_charging, "haal_prijzen", return_value=[]),
                patch.object(slim_charging, "ververs_status", return_value=status),
                patch.object(
                    slim_charging, "voer_commando", return_value=commando_resultaat
                ) as voer,
            ):
                resultaat = slim_charging.main()
        return resultaat, voer

    def test_statusfout_voorkomt_commando_en_geeft_fout(self):
        resultaat, voer = self.voer_main_uit(None)
        self.assertEqual(resultaat, 1)
        voer.assert_not_called()

    def test_mislukt_commando_geeft_fout(self):
        status = {
            "vehicle": "C10",
            "soc": 60,
            "chargeLimit": 80,
            "charging": False,
            "plugged": True,
            "thuis": True,
            "asleep": False,
            "driving": False,
        }
        resultaat, voer = self.voer_main_uit(status, (False, "mislukt"))
        self.assertEqual(resultaat, 1)
        voer.assert_called_once()

    def test_geslaagd_commando_blijft_succes(self):
        status = {
            "vehicle": "C10",
            "soc": 60,
            "chargeLimit": 80,
            "charging": False,
            "plugged": True,
            "thuis": True,
            "asleep": False,
            "driving": False,
        }
        resultaat, _ = self.voer_main_uit(status, (True, "ok"))
        self.assertEqual(resultaat, 0)

    def test_slim_uit_blijft_verwachte_noop(self):
        resultaat, voer = self.voer_main_uit(None, slim=False)
        self.assertEqual(resultaat, 0)
        voer.assert_not_called()


class WorkflowGuardTest(unittest.TestCase):
    def test_commando_followup_is_conditioneel(self):
        for bestand, toggle in (("leapmotor-command.yml", "leap"), ("tesla-command.yml", "tesla")):
            tekst = (ROOT / ".github" / "workflows" / bestand).read_text(encoding="utf-8")
            self.assertIn("id: commando", tekst)
            self.assertIn("id: status", tekst)
            self.assertIn('if [ "$STATUS_VERVERST" != "true" ]', tekst)
            self.assertIn(f".slim.{toggle}", tekst)
            self.assertIn('gh workflow run "Slim laden"', tekst)
            self.assertIn("steps.commando.outcome == 'success'", tekst)
            self.assertIn("steps.commando.outcome == 'failure'", tekst)

    def test_status_followup_gebruikt_eigen_toggle_en_publicatie(self):
        for bestand, toggle in (("leapmotor-status.yml", "leap"), ("tesla-status.yml", "tesla")):
            tekst = (ROOT / ".github" / "workflows" / bestand).read_text(encoding="utf-8")
            self.assertIn("if: steps.publiceer.outputs.gewijzigd == 'ja'", tekst)
            self.assertIn(f".slim.{toggle}", tekst)
            self.assertNotIn("[.slim.leap // false, .slim.tesla // false] | any", tekst)

    def test_settings_en_slim_publicatie_hebben_guards(self):
        instellingen = (ROOT / ".github" / "workflows" / "slim-instellingen.yml").read_text(encoding="utf-8")
        slim = (ROOT / ".github" / "workflows" / "slim-charging.yml").read_text(encoding="utf-8")
        self.assertIn("if: steps.publiceer.outputs.gewijzigd == 'ja'", instellingen)
        self.assertIn("id: slim", slim)
        self.assertIn("steps.slim.outcome == 'failure'", slim)


if __name__ == "__main__":
    unittest.main(verbosity=2)
