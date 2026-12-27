#!/usr/bin/env python3
"""Centraal versiebeheer: werk de app-versie op ÉÉN plek bij.

De VERSION-file in de repo-root is de enige bron van waarheid. Dit script
werkt die file bij én alle verwijzingen erin in js/app.js, sw.js,
index.html en manifest.json (footer-versie, service-worker-cache en alle
?v=-cache-busters).

Gebruik (vanuit de repo-root):
    python3 scripts/bump_version.py          # verhoog met 1 (v425 -> v426)
    python3 scripts/bump_version.py v430     # zet expliciet op v430

Controleer daarna dat alles consistent is:
    python3 test/test_version_consistency.py
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / "VERSION"
TARGETS = [
    ROOT / "js" / "app.js",
    ROOT / "sw.js",
    ROOT / "index.html",
    ROOT / "manifest.json",
]

VERSIES_RE = re.compile(r"^v(\d+)$")


def lees_huidige_versie():
    tekst = VERSION_FILE.read_text(encoding="utf-8").strip()
    if not VERSIES_RE.match(tekst):
        raise SystemExit(f"VERSION bevat ongeldige waarde: {tekst!r} (verwacht bv. v425)")
    return tekst


def normaliseer(argument):
    """Accepteer '426' of 'v426' en geef 'v426' terug."""
    tekst = argument.strip()
    if tekst.isdigit():
        tekst = "v" + tekst
    if not VERSIES_RE.match(tekst):
        raise SystemExit(f"Ongeldige versie: {argument!r} (verwacht bv. v426 of 426)")
    return tekst


def main():
    huidig = lees_huidige_versie()
    nieuw = normaliseer(sys.argv[1]) if len(sys.argv) > 1 else f"v{int(huidig[1:]) + 1}"
    nummer = nieuw[1:]

    VERSION_FILE.write_text(nieuw + "\n", encoding="utf-8")
    gewijzigd = [str(VERSION_FILE.relative_to(ROOT))]
    for pad in TARGETS:
        tekst = pad.read_text(encoding="utf-8")
        nieuw_tekst = re.sub(r'APP_VERSION = "v\d+"', f'APP_VERSION = "{nieuw}"', tekst)
        nieuw_tekst = re.sub(r"stroomprijzen-v\d+", f"stroomprijzen-{nieuw}", nieuw_tekst)
        # Alle ?v=<cijfers>-cache-busters; ?v=${...} (template-literals) blijft ongemoeid.
        nieuw_tekst = re.sub(r"\?v=\d+", f"?v={nummer}", nieuw_tekst)
        if nieuw_tekst != tekst:
            pad.write_text(nieuw_tekst, encoding="utf-8")
            gewijzigd.append(str(pad.relative_to(ROOT)))

    print(f"Versie {huidig} -> {nieuw}")
    for pad in gewijzigd:
        print(f"  bijgewerkt: {pad}")
    print("Controleer met: python3 test/test_version_consistency.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
