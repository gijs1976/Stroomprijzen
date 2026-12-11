import json
import os
import re
import sys
from datetime import datetime, timezone

STATE_FILE = "slim-state.json"

DEFAULTS = {
    "slim": {"leap": False, "tesla": False},
    "eindtijd": {"leap": "", "tesla": ""},
    "prioriteit": {"leap": "soc", "tesla": "soc"},
    "powerKw": {"leap": 3.5, "tesla": 6.5},
    "capKwh": {"leap": 28.4, "tesla": 65.0},
    "laatsteSoc": {"leap": None, "tesla": None},
    "laatsteLimiet": {"leap": None, "tesla": None},
    "laatsteSlimStop": {"leap": None, "tesla": None},
    "teLangzaam": {"leap": "", "tesla": ""},
    "minSoc": 20,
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
    for sleutel in ("slim", "eindtijd", "prioriteit", "powerKw", "capKwh", "laatsteSoc", "laatsteLimiet", "laatsteSlimStop", "teLangzaam"):
        if not isinstance(state.get(sleutel), dict):
            state[sleutel] = dict(DEFAULTS[sleutel])
        state[sleutel] = {**DEFAULTS[sleutel], **state[sleutel]}

    state["slim"]["leap"] = os.environ.get("SLIM_LEAP") == "true"
    state["slim"]["tesla"] = os.environ.get("SLIM_TESLA") == "true"

    state["eindtijd"]["leap"] = geldige_tijd(os.environ.get("EINDTIJD_LEAP"))
    state["eindtijd"]["tesla"] = geldige_tijd(os.environ.get("EINDTIJD_TESLA"))

    for naam, sleutel in (("leap", "PRIO_LEAP"), ("tesla", "PRIO_TESLA")):
        prio = (os.environ.get(sleutel) or "").strip()
        if prio in ("duur", "soc"):
            state["prioriteit"][naam] = prio

    if not isinstance(state.get("minSoc"), (int, float)) or isinstance(state.get("minSoc"), bool) or not 5 <= state["minSoc"] <= 100:
        state["minSoc"] = DEFAULTS["minSoc"]
    env_min = (os.environ.get("MIN_SOC") or "").strip()
    if env_min:
        try:
            waarde = int(float(env_min.replace(",", ".")))
            if 5 <= waarde <= 100:
                state["minSoc"] = waarde
        except ValueError:
            pass

    state["updatedAt"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    # client-timestamp: bij gelijktijdige runs wint alleen de nieuwste (publish-guard)
    try:
        state["settingsTs"] = int(os.environ.get("CLIENT_TS") or 0)
    except ValueError:
        state["settingsTs"] = 0

    with open(STATE_FILE, "w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=2)
        handle.write("\n")

    print(
        "Instellingen: "
        f"slim C10={state['slim']['leap']} Max={state['slim']['tesla']}, "
        f"eindtijd C10={state['eindtijd']['leap'] or 'geen'} Max={state['eindtijd']['tesla'] or 'geen'}, "
        f"leidend C10={state['prioriteit']['leap']} Max={state['prioriteit']['tesla']}, "
        f"min. lading={int(state['minSoc'])}%"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
