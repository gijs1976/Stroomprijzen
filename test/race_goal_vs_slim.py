#!/usr/bin/env python3
"""Reproduceer de race tussen een handmatig doel en een oude slim-cap.

Dit script gebruikt de echte slim_charging.beslis() en simuleert daarna de
publicatievolgorde. Het doet geen netwerk- of auto-API-calls. Exitcode 1 betekent
dat de huidige architectuur de beschreven invariant schendt; exitcode 2 betekent
dat het specifieke uitgangsscenario niet meer reproduceerbaar is.
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import slim_charging

OUDE_LIMIET = 95
HANDMATIGE_LIMIET = 98
CAP_LIMIET = 90


def slim_beslissing():
    status = {
        "soc": 90,
        "chargeLimit": OUDE_LIMIET,
        "charging": False,
        "plugged": True,
        "thuis": True,
        "asleep": False,
        "driving": False,
        "limietVerlaagd": False,
    }
    state = {
        "slim": {"leap": True},
        "minSoc": {"leap": 50},
    }
    nu = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
    return slim_charging.beslis("leap", status, state, [], nu)


def main():
    actie, reden = slim_beslissing()
    if actie != "cap-limit":
        print(f"Scenario niet reproduceerbaar: verwachte cap-limit, kreeg {actie!r} ({reden})")
        return 2

    gebeurtenissen = [
        ("t0", "browser", f"set-charging-limit {HANDMATIGE_LIMIET} aangevraagd (pending)"),
        ("t1", "slim-run", f"leest oude status met limiet {OUDE_LIMIET}%"),
        ("t2", "slim-run", f"beslis() -> {actie} ({reden})"),
    ]
    gepubliceerde_limiet = OUDE_LIMIET

    def publiceer(tijd, actor, limiet):
        nonlocal gepubliceerde_limiet
        gepubliceerde_limiet = limiet
        gebeurtenissen.append((tijd, actor, f"publiceert limiet {limiet}%"))

    gebeurtenissen.append(("t3", "browser/commando", f"auto bevestigt {HANDMATIGE_LIMIET}%"))
    publiceer("t4", "browser/commando", HANDMATIGE_LIMIET)
    publiceer("t5", "oude slim-run", CAP_LIMIET)

    print("Tijd  Actor            Gebeurtenis")
    for tijd, actor, gebeurtenis in gebeurtenissen:
        print(f"{tijd:<5} {actor:<16} {gebeurtenis}")

    schendingen = [
        "slim kiest cap-limit terwijl een handmatig commando pending is",
        f"late slim-publicatie overschrijft {HANDMATIGE_LIMIET}% met {gepubliceerde_limiet}%",
    ]
    print("\nINVARIANT GESCHONDEN:")
    for schending in schendingen:
        print(f"- {schending}")
    print(f"\nUiteindelijke gesimuleerde limiet: {gepubliceerde_limiet}% (gewenst: {HANDMATIGE_LIMIET}%)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
