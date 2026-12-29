"""Consistentietest voor het centrale versiebeheer.

De VERSION-file in de repo-root is de enige bron van waarheid. Deze test
controleert dat alle versie-verwijzingen in js/app.js, sw.js, index.html en
manifest.json overeenkomen met VERSION, en dat er geen abweichende
?v=-nummers of oude APP_VERSION/CACHE-namen meer rondslingeren.

Draaien vanuit de repo-root:
    python3 test/test_version_consistency.py
"""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGETS = [
    ROOT / "js" / "app.js",
    ROOT / "sw.js",
    ROOT / "index.html",
    ROOT / "manifest.json",
]


class VersieConsistentieTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.versie = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        cls.nummer = cls.versie.lstrip("v")
        cls.teksten = {pad: pad.read_text(encoding="utf-8") for pad in TARGETS}

    def test_version_file_formaat(self):
        self.assertRegex(self.versie, r"^v\d+$")

    def test_app_js_footer_versie(self):
        self.assertIn(f'APP_VERSION = "{self.versie}"', self.teksten[ROOT / "js" / "app.js"])

    def test_sw_cache_naam(self):
        self.assertIn(f"stroomprijzen-{self.versie}", self.teksten[ROOT / "sw.js"])

    def test_alle_cache_busters_gelijk_aan_version(self):
        for pad, tekst in self.teksten.items():
            gevonden = set(re.findall(r"\?v=(\d+)", tekst))
            self.assertEqual(
                gevonden,
                {self.nummer},
                f"{pad.relative_to(ROOT)}: afwijkende ?v=-nummers {gevonden} i.p.v. {self.nummer}",
            )

    def test_geen_andere_appVersie_of_cache_namen(self):
        for pad, tekst in self.teksten.items():
            for oud in set(re.findall(r'APP_VERSION = "(v\d+)"', tekst)) | set(
                re.findall(r"stroomprijzen-(v\d+)", tekst)
            ):
                self.assertEqual(
                    oud,
                    self.versie,
                    f"{pad.relative_to(ROOT)}: oude versie {oud} naast {self.versie}",
                )

    def test_verwachte_aantallen_verwijzingen(self):
        """Vangstnet als er per ongelijk een verwijzing verdwijnt."""
        verwacht = {
            "js/app.js": 3,   # prices.js- en car-state.js-imports + sw.js-registratie
            "sw.js": 6,       # ASSETS-lijst inclusief car-state.js
            "index.html": 4,  # manifest, favicon, css, app.js
            "manifest.json": 4,  # icoon-verwijzingen
        }
        for pad, tekst in self.teksten.items():
            naam = str(pad.relative_to(ROOT))
            aantal = len(re.findall(r"\?v=\d+", tekst))
            self.assertEqual(aantal, verwacht[naam], f"{naam}: {aantal} i.p.v. {verwacht[naam]} verwijzingen")


if __name__ == "__main__":
    unittest.main(verbosity=2)
