"""Tests voor commando-retry en de Tesla-tokencheck."""

import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, mock_open, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

fake_api = types.ModuleType("leapmotor_api")
fake_api.LeapmotorApiClient = object
with patch.dict(sys.modules, {"leapmotor_api": fake_api}):
    import leapmotor_command
    import leapmotor_status

import tesla_token
import tesla_command


class LeapmotorRetryTest(unittest.TestCase):
    def test_token_fout_logt_opnieuw_in_en_probeert_eenmaal_opnieuw(self):
        client = Mock()
        with patch.object(
            leapmotor_command,
            "zet_laadplan",
            side_effect=[Exception("Token is invalid"), {"ok": True}],
        ) as zet_laadplan:
            resultaat = leapmotor_command.zet_laadplan_met_retry(client, "vin", 95)

        self.assertEqual(resultaat, {"ok": True})
        client.login.assert_called_once_with()
        self.assertEqual(zet_laadplan.call_count, 2)

    def test_andere_fout_wordt_niet_opnieuw_geprobeerd(self):
        client = Mock()
        with patch.object(
            leapmotor_command,
            "zet_laadplan",
            side_effect=ValueError("andere fout"),
        ) as zet_laadplan:
            with self.assertRaises(ValueError):
                leapmotor_command.zet_laadplan_met_retry(client, "vin", 95)

        client.login.assert_not_called()
        self.assertEqual(zet_laadplan.call_count, 1)
    def test_tweede_token_fout_wordt_niet_opnieuw_geprobeerd(self):
        client = Mock()
        with patch.object(
            leapmotor_command,
            "zet_laadplan",
            side_effect=[Exception("Token is invalid"), Exception("Token is invalid")],
        ) as zet_laadplan:
            with self.assertRaisesRegex(Exception, "Token is invalid"):
                leapmotor_command.zet_laadplan_met_retry(client, "vin", 95)

        client.login.assert_called_once_with()
        self.assertEqual(zet_laadplan.call_count, 2)

    def test_tijdelijke_certificaatfout_wordt_eenmaal_opnieuw_geprobeerd(self):
        client = Mock()
        client.login.side_effect = [Exception("Failed to issue certificate"), None]
        with patch.object(leapmotor_command.time, "sleep") as sleep:
            leapmotor_command.login_met_retry(client)

        self.assertEqual(client.login.call_count, 2)
        sleep.assert_called_once_with(leapmotor_command.LOGIN_RETRY_DELAY)

    def test_andere_loginfout_wordt_niet_opnieuw_geprobeerd(self):
        client = Mock()
        client.login.side_effect = Exception("invalid credentials")
        with patch.object(leapmotor_command.time, "sleep") as sleep:
            with self.assertRaisesRegex(Exception, "invalid credentials"):
                leapmotor_command.login_met_retry(client)

        self.assertEqual(client.login.call_count, 1)
        sleep.assert_not_called()

    def test_persistente_certificaatfout_blijft_zichtbaar_als_fout(self):
        client = Mock()
        client.login.side_effect = [
            Exception("Failed to issue certificate"),
            Exception("Failed to issue certificate"),
        ]
        with patch.object(leapmotor_command.time, "sleep"):
            with self.assertRaisesRegex(Exception, "Failed to issue certificate"):
                leapmotor_command.login_met_retry(client)

        self.assertEqual(client.login.call_count, 2)


class LeapmotorDoelBevestigingTest(unittest.TestCase):
    def test_doel_wordt_tegen_ruwe_auto_limiet_gecontroleerd(self):
        controle = leapmotor_command.bevestigingscontrole("set-charging-limit", "95")

        self.assertTrue(controle({"rawChargeLimit": 95, "chargeLimit": 99}))
        self.assertFalse(controle({"rawChargeLimit": 90, "chargeLimit": 95}))

    def test_status_bewaart_ruwe_limiet_naast_herstelweergave(self):
        battery = types.SimpleNamespace(
            soc=90,
            expected_mileage=132,
            charging_power_kw=0,
            charge_remain_time=None,
            ac_input_slow_charge=1,
            dc_input_fast_charge=0,
            charge_state=2,
            soc_setting=None,
        )
        status = types.SimpleNamespace(
            battery=battery,
            is_charging=False,
            is_parked=True,
            is_driving=False,
            driving=None,
            location=None,
            collect_time=None,
        )
        vehicle = types.SimpleNamespace(vin="test-vin", car_type="C10")
        client = Mock()
        client.get_vehicle_status.return_value = status
        client.get_charge_schedule.return_value = {"chargesoc": 90, "percent": 90}
        client.get_vehicle_raw_status.return_value = {}

        with patch.object(leapmotor_status, "herstel_limiet_uit_state", return_value=99):
            payload = leapmotor_status.verzamel_status(client, vehicle)

        self.assertEqual(payload["rawChargeLimit"], 90)
        self.assertEqual(payload["chargeLimit"], 99)
        self.assertTrue(payload["limietVerlaagd"])

    def test_bevestigd_doel_wordt_zichtbaar_zonder_oude_capmarkering(self):
        payload = {"rawChargeLimit": 95, "chargeLimit": 99, "limietVerlaagd": True}
        with (
            patch.object(leapmotor_command, "verzamel_status", return_value=payload),
            patch.object(leapmotor_command, "schrijf_status") as schrijf_status,
        ):
            bevestigd = leapmotor_command.lees_en_schrijf_status(
                Mock(), Mock(), "set-charging-limit", "95", timeout=0
            )

        self.assertTrue(bevestigd)
        geschreven = schrijf_status.call_args.args[0]
        self.assertEqual(geschreven["chargeLimit"], 95)
        self.assertNotIn("limietVerlaagd", geschreven)

    def test_niet_bevestigd_doel_wordt_als_mislukt_gerapporteerd(self):
        payload = {"rawChargeLimit": 90, "chargeLimit": 99}
        with (
            patch.object(leapmotor_command, "verzamel_status", return_value=payload),
            patch.object(leapmotor_command, "schrijf_status") as schrijf_status,
        ):
            bevestigd = leapmotor_command.lees_en_schrijf_status(
                Mock(), Mock(), "set-charging-limit", "95", timeout=0
            )

        self.assertFalse(bevestigd)
        geschreven = schrijf_status.call_args.args[0]
        self.assertEqual(geschreven["rawChargeLimit"], 90)
        self.assertEqual(geschreven["chargeLimit"], 99)


class LeapmotorDoelMainTest(unittest.TestCase):
    def voer_main_uit(self, bevestigd):
        client = Mock()
        client.get_vehicle_list.return_value = [types.SimpleNamespace(vin="test-vin")]
        with (
            patch.dict(os.environ, {
                "LEAPMOTOR_USERNAME": "test",
                "LEAPMOTOR_PASSWORD": "test",
                "LEAPMOTOR_PIN": "test",
                "ACTIE": "set-charging-limit",
                "PERCENTAGE": "95",
            }),
            patch.object(leapmotor_command, "LeapmotorApiClient", return_value=client),
            patch.object(leapmotor_command, "zet_laadplan_met_retry", return_value={}),
            patch.object(leapmotor_command, "lees_en_schrijf_status", return_value=bevestigd),
            patch.object(leapmotor_command, "bewaar_herstel_limiet") as bewaar_herstel,
        ):
            resultaat = leapmotor_command.main()
        return resultaat, bewaar_herstel

    def test_bevestigd_doel_wordt_na_de_controle_opgeslagen(self):
        resultaat, bewaar_herstel = self.voer_main_uit(True)

        self.assertEqual(resultaat, 0)
        bewaar_herstel.assert_called_once_with(95)

    def test_niet_bevestigd_doel_geeft_fout_en_wijzigt_herstel_niet(self):
        resultaat, bewaar_herstel = self.voer_main_uit(False)

        self.assertEqual(resultaat, 1)
        bewaar_herstel.assert_not_called()


class TeslaDoelBevestigingTest(unittest.TestCase):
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
            resultaat = tesla_command.schrijf_status_na_commando(
                "token", "id", "set-charging-limit", "95"
            )
        return resultaat

    def test_bevestigde_tesla_limiet_geeft_succes(self):
        self.assertTrue(self.voer_status_uit(95))

    def test_niet_bevestigde_tesla_limiet_geeft_fout(self):
        self.assertFalse(self.voer_status_uit(90))

    def voer_main_uit(self, bevestigd):
        with (
            patch.dict(os.environ, {"ACTIE": "set-charging-limit", "PERCENTAGE": "95"}),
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
            patch.object(
                tesla_command,
                "schrijf_status_na_commando",
                return_value=bevestigd,
            ),
        ):
            return tesla_command.main()

    def test_tesla_main_geeft_succes_bij_bevestigd_doel(self):
        self.assertEqual(self.voer_main_uit(True), 0)

    def test_tesla_main_geeft_fout_bij_niet_bevestigd_doel(self):
        self.assertEqual(self.voer_main_uit(False), 1)


class WakeStatusTest(unittest.TestCase):
    def test_tesla_wake_schrijft_direct_status(self):
        with (
            patch.dict(os.environ, {"ACTIE": "wake"}),
            patch.object(
                tesla_command,
                "read_file",
                side_effect=lambda name: {
                    "tesla-token.txt": "token",
                    "tesla-id.txt": "id",
                }.get(name, ""),
            ),
            patch.object(tesla_command, "wake_and_wait", return_value=True),
            patch.object(tesla_command, "schrijf_status_na_commando", return_value=True) as schrijf_status,
        ):
            resultaat = tesla_command.main()

        self.assertEqual(resultaat, 0)
        schrijf_status.assert_called_once_with("token", "id", "wake", "")

    def test_tesla_wake_zonder_status_geeft_fout(self):
        with (
            patch.dict(os.environ, {"ACTIE": "wake"}),
            patch.object(
                tesla_command,
                "read_file",
                side_effect=lambda name: {
                    "tesla-token.txt": "token",
                    "tesla-id.txt": "id",
                }.get(name, ""),
            ),
            patch.object(tesla_command, "wake_and_wait", return_value=True),
            patch.object(tesla_command, "schrijf_status_na_commando", return_value=False),
        ):
            self.assertEqual(tesla_command.main(), 1)

    def voer_c10_wake_uit(self, bevestigd):
        client = Mock()
        vehicle = types.SimpleNamespace(vin="test-vin")
        client.get_vehicle_list.return_value = [vehicle]
        with (
            patch.dict(os.environ, {
                "LEAPMOTOR_USERNAME": "test",
                "LEAPMOTOR_PASSWORD": "test",
                "LEAPMOTOR_PIN": "test",
                "ACTIE": "wake",
                "PERCENTAGE": "",
            }),
            patch.object(leapmotor_command, "LeapmotorApiClient", return_value=client),
            patch.object(leapmotor_command.time, "sleep"),
            patch.object(
                leapmotor_command,
                "lees_en_schrijf_status",
                return_value=bevestigd,
            ) as lees_status,
        ):
            resultaat = leapmotor_command.main()
        return resultaat, lees_status

    def test_c10_wake_bevestigt_status_in_dezelfde_run(self):
        resultaat, lees_status = self.voer_c10_wake_uit(True)

        self.assertEqual(resultaat, 0)
        self.assertEqual(lees_status.call_args.args[2:], ("wake", "", leapmotor_command.BEVESTIG_TIMEOUT))

    def test_c10_wake_zonder_status_geeft_fout(self):
        resultaat, _ = self.voer_c10_wake_uit(False)

        self.assertEqual(resultaat, 1)


class TeslaTokenCheckTest(unittest.TestCase):
    def test_slim_token_overslaan_leest_state_zonder_nameerror(self):
        with (
            patch.dict(os.environ, {"SLIM_TOKEN_SKIP": "1"}),
            patch("builtins.open", mock_open(read_data='{"slim":{"tesla":false}}')),
        ):
            self.assertTrue(tesla_token.slim_token_overslaan())


if __name__ == "__main__":
    unittest.main(verbosity=2)
