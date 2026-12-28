"""Tests voor de vensterstrategie van scripts/accu_status.py."""

import sys
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import accu_status

UUR_MS = 3600_000
NU_MS = 1_800_000_000_000


class HaalSocHistorieTest(unittest.TestCase):
    def test_start_met_twee_24u_vensters_zonder_48u_of_minuutrest(self):
        calls = []
        sleeps = []

        def fake_fetch(opener, installatie, start, end):
            calls.append((start, end))
            return [[start, 50.0]]

        with (
            patch.object(accu_status, "_haal_historie_venster", side_effect=fake_fetch),
            patch.object(accu_status.time, "sleep", side_effect=sleeps.append),
        ):
            punten = accu_status.haal_soc_historie(None, "test", NU_MS)

        end = NU_MS + 60_000
        start = end - accu_status.HISTORY_RETENTIE_MS
        self.assertEqual(
            calls,
            [
                (start, start + 24 * UUR_MS),
                (start + 24 * UUR_MS, end),
            ],
        )
        self.assertEqual(sleeps, [3])
        self.assertEqual(len(punten), 2)

    def test_400_bij_24u_geeft_acht_6u_vensters_zonder_minuutrest(self):
        calls = []
        sleeps = []

        def fake_fetch(opener, installatie, start, end):
            calls.append((start, end))
            if len(calls) == 1:
                raise urllib.error.HTTPError(
                    "https://example.test/", 400, "Bad Request", None, None
                )
            return [[start, 50.0]]

        with (
            patch.object(accu_status, "_haal_historie_venster", side_effect=fake_fetch),
            patch.object(accu_status.time, "sleep", side_effect=sleeps.append),
        ):
            punten = accu_status.haal_soc_historie(None, "test", NU_MS)

        self.assertEqual(len(calls), 9)
        self.assertEqual(calls[0][1] - calls[0][0], 24 * UUR_MS)
        self.assertEqual(
            [end - start for start, end in calls[1:]],
            [6 * UUR_MS] * 8,
        )
        self.assertEqual(sleeps, [2] * 7)
        self.assertEqual(len(punten), 8)


if __name__ == "__main__":
    unittest.main(verbosity=2)
