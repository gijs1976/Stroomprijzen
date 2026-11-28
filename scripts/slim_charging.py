import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Amsterdam")
API_URL = "https://api.energyzero.nl/v1/energyprices"
STATE_FILE = "slim-state.json"
STATUS_FILES = {"leap": "leap-status.json", "tesla": "tesla-status.json"}
STATUS_SCRIPTS = {
    "leap": "scripts/leapmotor_status.py",
    "tesla": "scripts/tesla_status.py",
}
COMMAND_SCRIPTS = {
    "leap": "scripts/leapmotor_command.py",
    "tesla": "scripts/tesla_command.py",
}
CARS = ("leap", "tesla")
DEFAULTS = {
    "slim": {"leap": False, "tesla": False},
    "blokUur": 4,
    "powerKw": {"leap": 3.2, "tesla": 6.5},
    "capKwh": {"leap": 28.4, "tesla": 65.0},
    "powerGemeten": {"leap": None, "tesla": None},
}


def load_json(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def haal_prijzen():
    nu = datetime.now(TZ)
    van = datetime(nu.year, nu.month, nu.day, tzinfo=TZ)
    tot = van + timedelta(days=2) - timedelta(milliseconds=1)
    params = urllib.parse.urlencode(
        {
            "fromDate": van.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "tillDate": tot.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.999Z"),
            "interval": "4",
            "usageType": "1",
            "inclBtw": "true",
        }
    )
    req = urllib.request.Request(f"{API_URL}?{params}", headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode())
    punten = []
    for item in data.get("Prices") or []:
        start = datetime.fromisoformat(item["readingDate"].replace("Z", "+00:00"))
        punten.append({"start": start, "price": float(item["price"])})
    punten.sort(key=lambda p: p["start"])
    return punten


def goedkoopste_blok(punten, blok_uren, nu):
    reeks = [p for p in punten if p["start"] + timedelta(hours=1) > nu]
    if len(reeks) < blok_uren:
        return None
    beste = None
    som = 0.0
    for i, punt in enumerate(reeks):
        som += punt["price"]
        if i >= blok_uren:
            som -= reeks[i - blok_uren]["price"]
        if i >= blok_uren - 1:
            gem = som / blok_uren
            if beste is None or gem < beste["gem"]:
                beste = {
                    "start": reeks[i - blok_uren + 1]["start"],
                    "eind": reeks[i]["start"] + timedelta(hours=1),
                    "gem": gem,
                }
    return beste


def klok(moment):
    return moment.astimezone(TZ).strftime("%H:%M")


def beslis(naam, status, state, blok, nu):
    if not (state.get("slim") or {}).get(naam):
        return None, "slim uit"
    if not status:
        return None, "geen status"
    if status.get("driving"):
        return None, "onderweg"
    if status.get("asleep"):
        if blok and blok["start"] <= nu < blok["eind"]:
            return "charging-start", "slim blok is begonnen (auto wordt gewekt)"
        return None, "slaapt"
    if status.get("plugged") is not True:
        return None, "niet aangesloten"
    soc = status.get("soc")
    limiet = status.get("chargeLimit")
    if soc is None or limiet is None or soc >= limiet:
        return None, "doel bereikt of onbekend"
    in_blok = bool(blok and blok["start"] <= nu < blok["eind"])
    if in_blok:
        if status.get("charging"):
            return None, "laadt al in het slimme blok"
        return "charging-start", "slim blok is begonnen"
    if status.get("charging"):
        return "charging-stop", "buiten het slimme blok"
    return None, "buiten het slimme blok"


def voer_commando(naam, actie):
    omgeving = dict(os.environ)
    omgeving["ACTIE"] = actie
    try:
        resultaat = subprocess.run(
            [sys.executable, COMMAND_SCRIPTS[naam]],
            env=omgeving,
            capture_output=True,
            text=True,
            timeout=420,
        )
    except subprocess.TimeoutExpired:
        return False, "timeout"
    uitvoer = (resultaat.stdout or "") + (resultaat.stderr or "")
    regels = [regel for regel in uitvoer.strip().splitlines() if regel.strip()]
    samenvatting = regels[-1] if regels else f"exit {resultaat.returncode}"
    return resultaat.returncode == 0, samenvatting


def ververs_status(naam):
    try:
        subprocess.run(
            [sys.executable, STATUS_SCRIPTS[naam]],
            capture_output=True,
            text=True,
            timeout=180,
        )
    except subprocess.TimeoutExpired:
        pass
    return load_json(STATUS_FILES[naam])


def main():
    state = {k: dict(v) if isinstance(v, dict) else v for k, v in DEFAULTS.items()}
    opgeslagen = load_json(STATE_FILE) or {}
    for sleutel in ("slim", "powerKw", "capKwh", "powerGemeten"):
        if isinstance(opgeslagen.get(sleutel), dict):
            state[sleutel] = {**state[sleutel], **opgeslagen[sleutel]}
    if isinstance(opgeslagen.get("blokUur"), int) and 2 <= opgeslagen["blokUur"] <= 8:
        state["blokUur"] = opgeslagen["blokUur"]

    actieve_autos = [naam for naam in CARS if (state.get("slim") or {}).get(naam)]
    if not actieve_autos:
        print("Slim laden staat voor beide auto's uit; niets te doen")
        return 0

    nu = datetime.now(timezone.utc)
    try:
        punten = haal_prijzen()
    except Exception as fout:
        print(f"Stroomprijzen ophalen mislukt: {fout}")
        return 1
    blok = goedkoopste_blok(punten, state["blokUur"], nu)
    if blok:
        print(
            f"Goedkoopste {state['blokUur']}-uurs blok (vanaf nu): "
            f"{klok(blok['start'])} - {klok(blok['eind'])} (gem. {blok['gem']:.4f} EUR/kWh)"
        )
    else:
        print("Onvoldoende prijzen voor een slim blok; niets doen")

    gewijzigde_status = False
    acties_gedaan = False
    for naam in actieve_autos:
        status = ververs_status(naam)
        if status is not None:
            gewijzigde_status = True
        actie, reden = beslis(naam, status, state, blok, nu)
        label = (status or {}).get("vehicle") or naam
        print(f"{label}: {reden}")
        if actie:
            print(f"  -> {actie} versturen...")
            gelukt, samenvatting = voer_commando(naam, actie)
            print(f"  -> {'gelukt' if gelukt else 'mislukt'}: {samenvatting}")
            if gelukt:
                acties_gedaan = True
                nieuwe_status = ververs_status(naam)
                if nieuwe_status is not None:
                    status = nieuwe_status
                    gewijzigde_status = True
        if status and status.get("charging") and (status.get("powerKw") or 0) >= 1:
            state["powerGemeten"][naam] = round(float(status["powerKw"]), 2)

    if gewijzigde_status or acties_gedaan:
        state["updatedAt"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        save_json(STATE_FILE, state)
        print("slim-state.json bijgewerkt")
    return 0


if __name__ == "__main__":
    sys.exit(main())
