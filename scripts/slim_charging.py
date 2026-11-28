import json
import math
import os
import re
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
    "eindtijd": {"leap": "", "tesla": ""},
    "prioriteit": {"leap": "soc", "tesla": "soc"},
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


def goedkoopste_blok_in(reeks, uren):
    if uren <= 0 or len(reeks) < uren:
        return None
    beste = None
    som = 0.0
    for i, punt in enumerate(reeks):
        som += punt["price"]
        if i >= uren:
            som -= reeks[i - uren]["price"]
        if i >= uren - 1:
            gem = som / uren
            if beste is None or gem < beste["gem"]:
                beste = {
                    "start": reeks[i - uren + 1]["start"],
                    "eind": reeks[i]["start"] + timedelta(hours=1),
                    "gem": gem,
                }
    return beste


def goedkoopste_blok(punten, blok_uren, nu):
    reeks = [p for p in punten if p["start"] + timedelta(hours=1) > nu]
    return goedkoopste_blok_in(reeks, blok_uren)


def volgende_eindtijd(eindtijd, nu):
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", eindtijd or "")
    if not match:
        return None
    uur, minuut = int(match.group(1)), int(match.group(2))
    if uur > 23 or minuut > 59:
        return None
    lokaal = nu.astimezone(TZ)
    for dagen in (0, 1):
        kandidaat = lokaal.replace(hour=uur, minute=minuut, second=0, microsecond=0) + timedelta(days=dagen)
        if kandidaat > lokaal:
            return kandidaat.astimezone(timezone.utc)
    return None


def benodigde_uren(naam, status, state):
    if not status:
        return None
    soc = status.get("soc")
    doel = status.get("chargeLimit")
    cap = (state.get("capKwh") or {}).get(naam)
    gemeten = (state.get("powerGemeten") or {}).get(naam)
    power = (
        gemeten
        if isinstance(gemeten, (int, float)) and gemeten >= 1
        else (state.get("powerKw") or {}).get(naam)
    )
    if soc is None or doel is None or not cap or not power or power <= 0:
        return None
    nodig = ((doel - soc) / 100.0) * cap / power
    if nodig != nodig or nodig in (float("inf"), float("-inf")):
        return None
    return max(0, math.ceil(nodig))


def blok_voor_auto(naam, state, punten, nu, status):
    slider = state["blokUur"]
    soc_leidend = (state.get("prioriteit") or {}).get(naam) != "duur"
    nodig = benodigde_uren(naam, status, state)

    reeks = [p for p in punten if p["start"] + timedelta(hours=1) > nu]
    eindtijd = (state.get("eindtijd") or {}).get(naam) or ""
    eind = volgende_eindtijd(eindtijd, nu) if eindtijd else None
    binnen = [p for p in reeks if p["start"] + timedelta(hours=1) <= eind] if eind else reeks
    window_uren = len(binnen)

    if nodig is not None:
        duur = nodig
        if nodig > slider and not soc_leidend:
            duur = slider
    else:
        duur = slider
    conflict = (nodig is not None and nodig > slider) or (
        eind is not None and window_uren < duur
    )
    if eind is not None and window_uren < duur and soc_leidend:
        duur = window_uren

    if conflict:
        if nodig is not None and nodig > slider:
            if soc_leidend:
                melding = f"±{nodig} uur nodig voor het doel-SOC; blok verlengd naar {duur} uur"
            else:
                melding = f"±{nodig} uur nodig voor het doel-SOC; blok blijft {duur} uur"
        elif soc_leidend:
            melding = f"blok van {slider} uur past niet vóór {eindtijd}; ingekort tot {duur} uur"
        else:
            melding = f"blok van {slider} uur loopt voorbij de eindtijd {eindtijd}"
    else:
        melding = ""

    zoek = binnen if soc_leidend else reeks
    blok = goedkoopste_blok_in(zoek, min(duur, len(zoek))) if duur > 0 and zoek else None
    return blok, melding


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
    for sleutel in ("slim", "powerKw", "capKwh", "powerGemeten", "eindtijd", "prioriteit"):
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

    gewijzigde_status = False
    acties_gedaan = False
    for naam in actieve_autos:
        status = ververs_status(naam)
        if status is not None:
            gewijzigde_status = True
        label = (status or {}).get("vehicle") or naam
        blok, melding = blok_voor_auto(naam, state, punten, nu, status)
        if melding:
            print(f"{label}: {melding}")
        if blok:
            uren = round((blok["eind"] - blok["start"]).total_seconds() / 3600)
            print(
                f"{label}: laadperiode {klok(blok['start'])} - {klok(blok['eind'])} "
                f"(±{uren} uur, gem. {blok['gem']:.4f} EUR/kWh)"
            )
        actie, reden = beslis(naam, status, state, blok, nu)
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
