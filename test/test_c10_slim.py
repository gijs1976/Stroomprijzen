import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import c10_slim


T0 = datetime(2026, 12, 29, 12, 30, tzinfo=timezone.utc)


def prijzen(goedkoop_uur):
    return [
        {"start": T0.replace(minute=0, second=0, microsecond=0), "price": 0.1 if goedkoop_uur == 12 else 1.0},
        {"start": T0.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1), "price": 0.1 if goedkoop_uur == 13 else 1.0},
    ]


def status(**overrides):
    data = {
        "soc": 95,
        "chargeLimit": 97,
        "rawChargeLimit": 97,
        "charging": False,
        "plugged": True,
        "thuis": True,
        "asleep": False,
        "driving": False,
    }
    data.update(overrides)
    return data


def slim_state():
    return {
        "slim": {"leap": True, "tesla": False},
        "capKwh": {"leap": 28.4},
        "powerKw": {"leap": 3.5},
    }


class SlimBeslissingTest(unittest.TestCase):
    def setUp(self):
        self.desired = {"target": {"goalSoc": 97}, "manual": {}}
        patcher = patch.object(
            c10_slim.slim_charging.c10_bridge,
            "doel_uit_bestanden",
            side_effect=AssertionError("slimbeslissing mag geen lokaal desired-bestand lezen"),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_slim_uit_doet_geen_prijsrequest_of_commando(self):
        state = slim_state()
        state["slim"]["leap"] = False
        with patch.object(c10_slim.slim_charging, "haal_prijzen") as haal:
            resultaat = c10_slim.evalueer_slim(self.desired, state, status(), T0)
        haal.assert_not_called()
        self.assertIsNone(resultaat["command"])
        self.assertFalse(resultaat["presentation"]["enabled"])
        self.assertFalse(resultaat["presentation"]["appLaden"])
        self.assertEqual(resultaat["presentation"]["teLangzaam"], "")
        self.assertEqual(resultaat["presentation"]["laadblokken"]["uren"], [])

    def test_hogere_raw_limiet_buiten_blok_wordt_een_geverifieerde_cap(self):
        with patch.object(c10_slim.slim_charging, "haal_prijzen", return_value=prijzen(13)):
            resultaat = c10_slim.evalueer_slim(self.desired, slim_state(), status(), T0)
        self.assertEqual(resultaat["command"], {
            "action": "cap-limit",
            "source": "slim",
            "capSoc": 94,
            "baseChargeLimit": 97,
        })
        self.assertEqual(resultaat["presentation"]["action"], "cap-limit")
        self.assertEqual(len(resultaat["presentation"]["laadblokken"]["uren"]), 1)

    def test_bestaande_cap_wordt_niet_opnieuw_gezet(self):
        with patch.object(c10_slim.slim_charging, "haal_prijzen", return_value=prijzen(13)):
            resultaat = c10_slim.evalueer_slim(
                self.desired, slim_state(), status(rawChargeLimit=94), T0
            )
        self.assertIsNone(resultaat["command"])
        self.assertEqual(resultaat["presentation"]["reason"], "buiten de slimme uren")

    def test_laden_buiten_blok_wordt_een_stop(self):
        with patch.object(c10_slim.slim_charging, "haal_prijzen", return_value=prijzen(13)):
            resultaat = c10_slim.evalueer_slim(
                self.desired, slim_state(), status(charging=True), T0
            )
        self.assertEqual(resultaat["command"], {"action": "charging-stop", "source": "slim"})

    def test_niet_laden_in_goedkoop_uur_wordt_een_start(self):
        with patch.object(c10_slim.slim_charging, "haal_prijzen", return_value=prijzen(12)):
            resultaat = c10_slim.evalueer_slim(self.desired, slim_state(), status(), T0)
        self.assertEqual(resultaat["command"], {"action": "charging-start", "source": "slim"})

    def test_app_laden_en_stop_tijd_blijven_in_de_volgende_beslissing_behouden(self):
        with patch.object(c10_slim.slim_charging, "haal_prijzen", return_value=prijzen(12)):
            start = c10_slim.evalueer_slim(self.desired, slim_state(), status(), T0)
        self.assertTrue(start["presentation"]["appLaden"])

        laden = status(charging=True, slimDecision=start["presentation"])
        with patch.object(c10_slim.slim_charging, "haal_prijzen", return_value=prijzen(12)):
            vervolg = c10_slim.evalueer_slim(
                self.desired, slim_state(), laden, T0 + timedelta(minutes=15)
            )
        self.assertIsNone(vervolg["command"])
        self.assertTrue(vervolg["presentation"]["appLaden"])

        stoppen = status(charging=True, slimDecision=vervolg["presentation"])
        stop_tijd = T0 + timedelta(minutes=20)
        with patch.object(c10_slim.slim_charging, "haal_prijzen", return_value=prijzen(13)):
            stop = c10_slim.evalueer_slim(self.desired, slim_state(), stoppen, stop_tijd)
        self.assertEqual(stop["command"], {"action": "charging-stop", "source": "slim"})
        self.assertFalse(stop["presentation"]["appLaden"])
        self.assertEqual(stop["presentation"]["laatsteSlimStop"], stop_tijd.isoformat())
        self.assertEqual(stop["presentation"]["laatsteSlimStopSoc"], 95)

        na_stop = status(
            rawChargeLimit=94,
            charging=False,
            slimDecision=stop["presentation"],
        )
        with patch.object(c10_slim.slim_charging, "haal_prijzen", return_value=prijzen(13)):
            verder = c10_slim.evalueer_slim(
                self.desired, slim_state(), na_stop, stop_tijd + timedelta(minutes=5)
            )
        self.assertIsNone(verder["command"])
        self.assertEqual(verder["presentation"]["laatsteSlimStop"], stop_tijd.isoformat())
        self.assertEqual(verder["presentation"]["laatsteSlimStopSoc"], 95)

    def test_bestaande_slimsessie_en_legacy_stop_historiek_blijven_behouden(self):
        state = slim_state()
        state["slim"]["leap"] = False
        state["appLaden"] = {"leap": True}
        state["laatsteSlimStop"] = {"leap": "2026-12-29T11:45:01+00:00"}
        state["laatsteSlimStopSoc"] = {"leap": 95}
        actual = status(slimDecision={
            "appLaden": True,
            "laatsteSlimStop": None,
            "laatsteSlimStopSoc": None,
        })
        resultaat = c10_slim.evalueer_slim(self.desired, state, actual, T0)
        self.assertTrue(resultaat["presentation"]["appLaden"])
        self.assertEqual(
            resultaat["presentation"]["laatsteSlimStop"],
            "2026-12-29T11:45:01+00:00",
        )
        self.assertEqual(resultaat["presentation"]["laatsteSlimStopSoc"], 95)


if __name__ == "__main__":
    unittest.main()
