"""Tests voor de waarschuwingslogica in scripts/mail_waarschuwing.py.

Met name de asleep-guard: een slapende auto heeft een verouderde
"charging"-waarde in het statusbestand en mag daardoor geen warnmail
triggeren. De app (js/app.js, berekenAccuWaarschuwing) sloeg slapende
auto's al over; de mail-check deed dat niet.

Draaien vanuit de repo-root:
    python3 test/test_mail_waarschuwing.py
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from mail_waarschuwing import laadt_buiten_slim, state_voor_auto

UUR_MS = 1767225600000  # willekeurige uur-start in ms


def status(**overrides):
    basis = {"charging": True, "asleep": False}
    basis.update(overrides)
    return basis


def state(slim=True, uren=None):
    return {
        "slim": {"leap": slim, "tesla": slim},
        "laadblokken": {
            "leap": {"uren": uren or []},
            "tesla": {"uren": uren or []},
        },
    }


class LaadtBuitenSlimTest(unittest.TestCase):
    def test_slapende_auto_met_verouderde_charging_geeft_geen_warning(self):
        self.assertFalse(
            laadt_buiten_slim("leap", status(asleep=True), state(slim=False), UUR_MS)
        )

    def test_ladende_auto_buiten_blok_met_slim_uit_geeft_wel_warning(self):
        self.assertTrue(laadt_buiten_slim("leap", status(), state(slim=False), UUR_MS))

    def test_ladende_auto_in_slim_blok_geeft_geen_warning(self):
        self.assertFalse(
            laadt_buiten_slim("leap", status(), state(slim=True, uren=[UUR_MS]), UUR_MS)
        )

    def test_ladende_auto_buiten_blok_met_slim_aan_geeft_wel_warning(self):
        self.assertTrue(laadt_buiten_slim("leap", status(), state(slim=True), UUR_MS))

    def test_niet_ladend_geeft_nooit_warning(self):
        self.assertFalse(
            laadt_buiten_slim("leap", status(charging=False), state(slim=False), UUR_MS)
        )

    def test_ontbrekende_status_geeft_geen_warning(self):
        self.assertFalse(laadt_buiten_slim("leap", None, state(slim=False), UUR_MS))

    def test_c10_gebruikt_de_laadblokken_uit_actual(self):
        basis = state(slim=True, uren=[])
        status_met_beslissing = {
            "slimDecision": {"laadblokken": {"uren": [UUR_MS]}},
        }
        car_state = state_voor_auto("leap", status_met_beslissing, basis)
        self.assertEqual(car_state["laadblokken"]["leap"]["uren"], [UUR_MS])
        self.assertFalse(laadt_buiten_slim("leap", status(), car_state, UUR_MS))
        self.assertEqual(basis["laadblokken"]["leap"]["uren"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
