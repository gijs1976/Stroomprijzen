import json
import os
import re
import sys
from datetime import datetime, timezone

STATE_FILE = "slim-state.json"

DEFAULTS = {
    "slim": {"leap": False, "tesla": False},
    "blokUur": 4,
    "eindtijd": {"leap": "", "tesla": ""},
    "prioriteit": {"leap": "soc", "tesla": "soc"},
    "powerKw": {"leap": 3.2, "tesla": 6.5},
    "capKwh": {"leap": 28.4, "tesla": 65.0},
    "powerGemeten": {"leap": None, "tesla": None},
    "powerMetingen": {"leap": [], "tesla": []},
}


def geldige_tijd(waarde):
    waarde = (waarde or "").strip()
    return waarde if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", waarde) else ""


def main():
    try:
        with open(STATE_FILE, encoding="utf-8") as handle:
            state = json.load(handle)
    except (OSError, ValueError):
        state = {k: dict(v) if isinstance(v, dict) else v for k, v in DEFAULTS.items()}
    for sleutel in ("slim", "eindtijd", "prioriteit", "powerKw", "capKwh", "powerGemeten", "powerMetingen"):
        if not isinstance(state.get(sleutel), dict):
            state[sleutel] = dict(DEFAULTS[sleutel])
        state[sleutel] = {**DEFAULTS[sleutel], **state[sleutel]}

    state["slim"]["leap"] = os.environ.get("SLIM_LEAP") == "true"
    state["slim"]["tesla"] = os.environ.get("SLIM_TESLA") == "true"

    blok = (os.environ.get("BLOK_UUR") or "").strip()
    if blok.isdigit() and 2 <= int(blok) <= 8:
        state["blokUur"] = int(blok)

    state["eindtijd"]["leap"] = geldige_tijd(os.environ.get("EINDTIJD_LEAP"))
    state["eindtijd"]["tesla"] = geldige_tijd(os.environ.get("EINDTIJD_TESLA"))

    for naam, sleutel in (("leap", "PRIO_LEAP"), ("tesla", "PRIO_TESLA")):
        prio = (os.environ.get(sleutel) or "").strip()
        if prio in ("duur", "soc"):
            state["prioriteit"][naam] = prio

    state["updatedAt"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

    with open(STATE_FILE, "w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=2)
        handle.write("\n")

    print(
        "Instellingen: "
        f"slim C10={state['slim']['leap']} Max={state['slim']['tesla']}, "
        f"blok {state['blokUur']} uur, "
        f"eindtijd C10={state['eindtijd']['leap'] or 'geen'} Max={state['eindtijd']['tesla'] or 'geen'}, "
        f"leidend C10={state['prioriteit']['leap']} Max={state['prioriteit']['tesla']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
