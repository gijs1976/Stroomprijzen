"""Tests voor haal_prijzen() in scripts/slim_charging.py.

De publieke EnergyZero-API geeft per date-parameter exact één lokale dag
terug (24 uurpunten). haal_prijzen() moet daarom vandaag én morgen
afzonderlijk opvragen en mergen; anders is de rest van vandaag onzichtbaar
voor de slim-laden-beslissingen (geverifieerd tegen de live API op
2026-12-27). Draaien vanuit de repo-root:

    python3 test/test_slim_charging.py
"""

import sys
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import slim_charging
from slim_charging import TZ, beslis, blok_voor_auto, haal_prijzen

VANDAAG = "27-12-2026"
MORGEN = "28-12-2026"
# Winterdatum: geen DST-overgang in dit venster.
NU_NL = datetime(2026, 12, 27, 13, 30, tzinfo=TZ)
NU_UTC = NU_NL.astimezone(timezone.utc)


def _response(dag_str, prijzen):
    """Bouw een API-response voor één lokale dag (24 uurpunten)."""
    middernacht = datetime.strptime(dag_str, "%d-%m-%Y").replace(tzinfo=TZ)
    basis = middernacht.astimezone(timezone.utc)
    return {
        "base": [
            {
                "start": (basis + timedelta(hours=h)).isoformat().replace("+00:00", "Z"),
                "price": {"value": str(prijzen[h % len(prijzen)])},
            }
            for h in range(24)
        ]
    }


def _404(datum):
    return urllib.error.HTTPError(
        f"https://example.test/?date={datum}", 404, "no prices found", None, None
    )


def _patch_venster(responses):
    def fake_haal(datum):
        resultaat = responses[datum]
        if isinstance(resultaat, Exception):
            raise resultaat
        return resultaat

    return patch.object(slim_charging, "_haal_venster", side_effect=fake_haal)


def _dagen(punten):
    return {p["start"].astimezone(TZ).strftime("%d-%m-%Y") for p in punten}


class HaalPrijzenTest(unittest.TestCase):
    def test_beide_dagen_gepubliseerd_geeft_48_punten_gesorteerd(self):
        responses = {
            VANDAAG: _response(VANDAAG, [0.10] * 24),
            MORGEN: _response(MORGEN, [0.20] * 24),
        }
        with _patch_venster(responses):
            punten = haal_prijzen(NU_UTC)
        self.assertEqual(len(punten), 48)
        self.assertEqual(_dagen(punten), {VANDAAG, MORGEN})
        starts = [p["start"] for p in punten]
        self.assertEqual(starts, sorted(starts))

    def test_morgen_404_geeft_nog_steeds_vandaag(self):
        responses = {VANDAAG: _response(VANDAAG, [0.10] * 24), MORGEN: _404(MORGEN)}
        with _patch_venster(responses):
            punten = haal_prijzen(NU_UTC)
        self.assertEqual(len(punten), 24)
        self.assertEqual(_dagen(punten), {VANDAAG})

    def test_vandaag_404_morgen_wel_geeft_morgen(self):
        responses = {VANDAAG: _404(VANDAAG), MORGEN: _response(MORGEN, [0.20] * 24)}
        with _patch_venster(responses):
            punten = haal_prijzen(NU_UTC)
        self.assertEqual(len(punten), 24)
        self.assertEqual(_dagen(punten), {MORGEN})

    def test_beide_dagen_404_gooit_valueerror(self):
        responses = {VANDAAG: _404(VANDAAG), MORGEN: _404(MORGEN)}
        with _patch_venster(responses):
            with self.assertRaises(ValueError):
                haal_prijzen(NU_UTC)

    def test_andere_http_fout_wordt_niet_geslikt(self):
        responses = {
            VANDAAG: urllib.error.HTTPError("https://example.test/", 500, "err", None, None),
            MORGEN: _response(MORGEN, [0.20] * 24),
        }
        with _patch_venster(responses):
            with self.assertRaises(urllib.error.HTTPError):
                haal_prijzen(NU_UTC)

    def test_overlappende_vensters_worden_gededupliceerd(self):
        # Als de API ooit weer een breder venster geeft, mogen er geen
        # dubbele uurpunten in het resultaat staan.
        dubbel = _response(VANDAAG, [0.10] * 24)
        dubbel["base"] += _response(MORGEN, [0.20] * 24)["base"]
        responses = {VANDAAG: dubbel, MORGEN: _response(MORGEN, [0.20] * 24)}
        with _patch_venster(responses):
            punten = haal_prijzen(NU_UTC)
        self.assertEqual(len(punten), 48)
        starts = [p["start"] for p in punten]
        self.assertEqual(len(starts), len(set(starts)))


class BeslisMetBeideDagenTest(unittest.TestCase):
    """Regressietest: met alleen 'morgen' in punten zou een ladende auto
    vandaag ten onrechte charging-stop krijgen ("buiten de slimme uren")."""

    def test_ladende_auto_in_goedkoop_uur_vandaag_wordt_niet_gestopt(self):
        #Vandaag 13:00 en 14:00 NL het goedkoopst; morgen overal duur.
        prijzen_vandaag = [0.30] * 24
        prijzen_vandaag[13] = 0.05
        prijzen_vandaag[14] = 0.06
        responses = {
            VANDAAG: _response(VANDAAG, prijzen_vandaag),
            MORGEN: _response(MORGEN, [0.40] * 24),
        }
        with _patch_venster(responses):
            punten = haal_prijzen(NU_UTC)

        state = {
            "slim": {"leap": True, "tesla": False},
            "eindtijd": {"leap": "", "tesla": ""},
            "powerKw": {"leap": 3.5, "tesla": 6.5},
            "capKwh": {"leap": 28.4, "tesla": 65.0},
            "minSoc": {"leap": 50, "tesla": 20},
            "laatsteSoc": {},
            "laatsteLimiet": {},
        }
        status = {
            "soc": 60,
            "chargeLimit": 80,
            "charging": True,
            "plugged": True,
            "thuis": True,
            "asleep": False,
            "driving": False,
            "powerKw": 3.2,
            "vehicle": "C10",
        }
        uren, _, _ = blok_voor_auto("leap", state, punten, NU_UTC, status)
        uur_nu = NU_UTC.replace(minute=0, second=0, microsecond=0)
        self.assertIn(uur_nu, uren, "het goedkope uur van vandaag moet in het blok zitten")
        actie, reden = beslis("leap", status, state, uren, NU_UTC)
        self.assertIsNone(actie, f"ladende auto in een slim uur mag niet gestopt worden ({reden})")


class SlimDoelBridgeTest(unittest.TestCase):
    def setUp(self):
        self.state = {
            "slim": {"leap": True, "tesla": False},
            "minSoc": {"leap": 50, "tesla": 20},
        }
        self.status = {
            "soc": 95,
            "chargeLimit": 97,
            "rawChargeLimit": 94,
            "charging": False,
            "plugged": True,
            "thuis": True,
            "asleep": False,
            "driving": False,
        }

    def beslis_met_doel(self, uren=None):
        with patch.object(slim_charging.c10_bridge, "doel_uit_bestanden", return_value=97):
            return beslis("leap", self.status, self.state, uren or [], NU_UTC)

    def test_bestaande_cap_wordt_niet_opnieuw_gezet(self):
        actie, _ = self.beslis_met_doel()
        self.assertIsNone(actie)

    def test_hogere_ruwe_limiet_wordt_buiten_blok_gecapt(self):
        self.status["rawChargeLimit"] = 98
        self.status["chargeLimit"] = 98
        actie, _ = self.beslis_met_doel()
        self.assertEqual(actie, "cap-limit")

    def test_laden_buiten_blok_stopt_nog_steeds(self):
        self.status["rawChargeLimit"] = 98
        self.status["charging"] = True
        actie, _ = self.beslis_met_doel()
        self.assertEqual(actie, "charging-stop")

    def test_slim_start_herstelt_het_nieuwe_doel(self):
        uur = NU_UTC.replace(minute=0, second=0, microsecond=0)
        actie, _ = self.beslis_met_doel([uur])
        self.assertEqual(actie, "charging-start")


if __name__ == "__main__":
    unittest.main(verbosity=2)
