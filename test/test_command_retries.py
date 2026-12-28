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

import tesla_token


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


class TeslaTokenCheckTest(unittest.TestCase):
    def test_slim_token_overslaan_leest_state_zonder_nameerror(self):
        with (
            patch.dict(os.environ, {"SLIM_TOKEN_SKIP": "1"}),
            patch("builtins.open", mock_open(read_data='{"slim":{"tesla":false}}')),
        ):
            self.assertTrue(tesla_token.slim_token_overslaan())


if __name__ == "__main__":
    unittest.main(verbosity=2)
