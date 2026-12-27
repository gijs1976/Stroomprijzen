import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Amsterdam")
PUBLIC_API_URL = "https://public.api.energyzero.nl/public/v1/prices"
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
    "eindtijd": {"leap": "", "tesla": ""},
    "prioriteit": {"leap": "soc", "tesla": "soc"},
    "powerKw": {"leap": 3.5, "tesla": 6.5},
    "capKwh": {"leap": 28.4, "tesla": 65.0},
    "laatsteSoc": {"leap": None, "tesla": None},
    "laatsteLimiet": {"leap": None, "tesla": None},
    "laatsteSlimStop": {"leap": None, "tesla": None},
    "laatsteSlimStopSoc": {"leap": None, "tesla": None},
    "limietHerstel": {"leap": None, "tesla": None},
    "appLaden": {"leap": False, "tesla": False},
    "teLangzaam": {"leap": "", "tesla": ""},
    "minSoc": {"leap": 50, "tesla": 20},
    "laadblokken": {
        "leap": {"uren": [], "melding": "", "nodig": None},
        "tesla": {"uren": [], "melding": "", "nodig": None},
    },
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


def parse_publieke_prijzen(data, dagen=None):
    # Filter op de toegestane lokale dagen (None = alles). De API geeft per
    # date-parameter één lokale dag terug; haal_prijzen() vraagt daarom
    # vandaag én morgen afzonderlijk op en merged de resultaten.
    punten = []
    for item in data.get("base") or []:
        try:
            start = datetime.fromisoformat(item["start"].replace("Z", "+00:00"))
            prijs = float(item["price"]["value"]) * 1.21
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if dagen is not None and start.astimezone(TZ).strftime("%d-%m-%Y") not in dagen:
            continue
        punten.append({"start": start, "price": prijs})
    punten.sort(key=lambda p: p["start"])
    return punten


def _haal_venster(datum):
    params = urllib.parse.urlencode(
        {
            "energyType": "ENERGY_TYPE_ELECTRICITY",
            "date": datum,
            "interval": "INTERVAL_HOUR",
        }
    )
    req = urllib.request.Request(
        f"{PUBLIC_API_URL}?{params}",
        headers={"Accept": "application/json", "User-Agent": "Stroomprijzen/1.0"},
    )
    # HTTP-fouten (o.a. 404 = nog niet gepubliceerd) gaan linea recta door naar
    # de aanroeper; alleen bij een vluchtige netwerkfout doen we 1x een retry.
    for poging in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as fout:
            if poging == 2:
                raise
            print(f"Netwerkfout bij ophalen prijzen ({fout}); 1x retry over 5s")
            time.sleep(5)


def haal_prijzen(nu=None):
    """Haal uurprijzen op voor vandaag én morgen en voeg ze samen.

    De publieke API geeft per date-parameter exact één lokale dag terug
    (24 uurpunten; geverifieerd tegen de live API). Vraag daarom beide dagen
    afzonderlijk op: met alleen 'morgen' zou de rest van vandaag onzichtbaar
    zijn voor blok_voor_auto/beslis (een ladende auto zou dan ten onrechte
    "buiten de slimme uren" stoppen). Een 404 (dag nog niet gepubliceerd,
    typisch morgen vóór ~13:00 NL) slaan we per dag over.
    """
    nu = (nu or datetime.now(timezone.utc)).astimezone(TZ)
    vandaag = nu.strftime("%d-%m-%Y")
    morgen = (nu + timedelta(days=1)).strftime("%d-%m-%Y")
    dagen = {vandaag, morgen}
    punten = []
    for datum in (vandaag, morgen):
        try:
            data = _haal_venster(datum)
        except urllib.error.HTTPError as fout:
            if fout.code != 404:
                raise
            print(f"Day-ahead voor {datum} nog niet gepubliceerd (404); die dag overslaan")
            continue
        punten.extend(parse_publieke_prijzen(data, dagen))
    # Dedupe op start (vensters kunnen overlappen) en sorteer op tijd.
    uniek = {p["start"]: p for p in punten}
    punten = sorted(uniek.values(), key=lambda p: p["start"])
    if not punten:
        raise ValueError(f"Geen publieke prijzen ontvangen voor {vandaag}/{morgen}")
    return punten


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
    soc = (status or {}).get("soc")
    if soc is None:
        soc = (state.get("laatsteSoc") or {}).get(naam)
    doel = (status or {}).get("chargeLimit")
    if doel is None:
        doel = (state.get("laatsteLimiet") or {}).get(naam)
    cap = (state.get("capKwh") or {}).get(naam)
    power = (state.get("powerKw") or {}).get(naam)
    # Zelfde effectieve power als in de conflict-projectie (blok_voor_auto):
    # reëel vermogen tijdens laden, anders ingestelde powerKw.
    if status and status.get("charging") and (status.get("powerKw") or 0) > 0:
        power = status["powerKw"]
    if soc is None or doel is None or not cap or not power or power <= 0:
        return None
    nodig = ((doel - soc) / 100.0) * cap / power
    if nodig != nodig or nodig in (float("inf"), float("-inf")):
        return None
    return max(0, math.ceil(nodig))


def goedkope_uren(reeks, aantal):
    gekozen = sorted(reeks, key=lambda p: p["price"])[:aantal]
    return sorted(p["start"] for p in gekozen)


def aaneengesloten_blok(reeks, duur, eind=None):
    """AANEENGESLOTEN blok van `duur` opeenvolgende uren waarvan het EINDE zo dicht
    mogelijk bij `eind` (gewenste eindtijd) ligt; bij gelijke afwijking: goedkoopst.
    Laadtijd-voorgang: het blok mag doorlopen voorbij de eindtijd, maar eindigt
    het liefst precies op de eindtijd."""
    if duur <= 0 or not reeks:
        return []
    gesorteerd = sorted(reeks, key=lambda p: p["start"])
    prijs = {p["start"]: p["price"] for p in reeks}
    start_set = {p["start"] for p in gesorteerd}
    hour = timedelta(hours=1)
    n = min(duur, len(reeks))
    beste = None
    beste_sleutel = None
    for p in gesorteerd:
        blok = []
        s = p["start"]
        for k in range(n):
            if s in start_set:
                blok.append(s)
            s = s + hour
        if len(blok) < n:
            continue
        kosten = sum(prijs[x] for x in blok)
        if eind is not None:
            einde = blok[-1] + hour
            sleutel = (abs((einde - eind).total_seconds()), kosten)
        else:
            sleutel = (0, kosten)
        if beste_sleutel is None or sleutel < beste_sleutel:
            beste_sleutel = sleutel
            beste = blok
    return sorted(beste) if beste else []


def blok_voor_auto(naam, state, punten, nu, status):
    nodig = benodigde_uren(naam, status, state)

    reeks = [p for p in punten if p["start"] + timedelta(hours=1) > nu]
    eindtijd = (state.get("eindtijd") or {}).get(naam) or ""
    eind = volgende_eindtijd(eindtijd, nu) if eindtijd else None
    binnen = [p for p in reeks if p["start"] + timedelta(hours=1) <= eind] if eind else reeks
    window_uren = len(binnen)

    duur = nodig if nodig is not None else 0
    conflict = False
    if eind is not None and window_uren < duur:
        conflict = True
        duur = window_uren  # altijd stoppen op de gekozen eindtijd

    melding = ""
    if conflict and nodig is not None:
        # Y% = verwachte SOC op de eindtijd; reëel vermogen tijdens laden, anders ingestelde powerKw
        power = None
        if status and status.get("charging") and (status.get("powerKw") or 0) > 0:
            power = status["powerKw"]
        if not power:
            power = (state.get("powerKw") or {}).get(naam) or 0
        soc_now = (status or {}).get("soc")
        if soc_now is None:
            soc_now = (state.get("laatsteSoc") or {}).get(naam)
        cap = (state.get("capKwh") or {}).get(naam) or 0
        if soc_now is not None and cap and power > 0:
            y = max(0, min(100, round(soc_now + (duur * power / cap) * 100)))
            melding = f"{nodig} uur nodig; op eindtijd {eindtijd} opgeladen tot {y}%"
        else:
            melding = f"±{nodig} uur nodig; vóór eindtijd {eindtijd} past maar {duur} uur"

    # Altijd binnen het eindtijd-venster: laden stopt op de gekozen eindtijd.
    zoek = binnen if eind is not None else reeks
    uren = goedkope_uren(zoek, min(duur, len(zoek))) if duur > 0 and zoek else []
    return uren, melding, nodig


def klok(moment):
    return moment.astimezone(TZ).strftime("%H:%M")


def te_langzaam_melding(naam, status, state, nu):
    if not status or not status.get("charging"):
        return ""
    werkelijk = status.get("powerKw") or 0
    vast = (state.get("powerKw") or {}).get(naam)
    if not werkelijk or werkelijk < 1 or not vast or werkelijk >= vast * 0.8:
        return ""
    soc = status.get("soc")
    doel = status.get("chargeLimit")
    cap = (state.get("capKwh") or {}).get(naam)
    if soc is None or doel is None or soc >= doel or not cap:
        return ""
    eindtijd = (state.get("eindtijd") or {}).get(naam) or ""
    eind = volgende_eindtijd(eindtijd, nu) if eindtijd else None
    if eind is None:
        return ""
    nodig_uur = ((doel - soc) / 100.0) * cap / werkelijk
    uren_tot_eind = (eind - nu).total_seconds() / 3600.0
    if nodig_uur <= uren_tot_eind:
        return ""
    werkelijk_txt = f"{werkelijk:.1f}".replace(".", ",")
    vast_txt = f"{vast:.1f}".replace(".", ",")
    return (
        f"laadt langzamer ({werkelijk_txt} kW i.p.v. {vast_txt} kW); "
        f"eindtijd {eindtijd} wordt niet gehaald"
    )


def beslis(naam, status, state, uren, nu):
    if not (state.get("slim") or {}).get(naam):
        return None, "slim uit"
    if not status:
        return None, "geen status"
    if status.get("driving"):
        return None, "onderweg"
    if status.get("thuis") is False:
        return None, "niet thuis"
    uur_start = nu.replace(minute=0, second=0, microsecond=0)
    in_blok = uur_start in uren
    if status.get("asleep"):
        if in_blok:
            return "charging-start", "slim uur is begonnen (auto wordt gewekt)"
        return None, "slaapt"
    if status.get("plugged") is not True:
        return None, "niet aangesloten"
    soc = status.get("soc")
    min_soc_state = state.get("minSoc") or {}
    min_soc = min_soc_state.get(naam) if isinstance(min_soc_state, dict) else min_soc_state
    if not isinstance(min_soc, (int, float)) or isinstance(min_soc, bool):
        min_soc = 50 if naam == "leap" else 20
    if (
        isinstance(min_soc, (int, float))
        and not isinstance(min_soc, bool)
        and soc is not None
        and soc < min_soc
    ):
        if status.get("charging"):
            return None, "laadt; direct opladen tot is actief"
        return "charging-start", f"direct opladen tot {int(min_soc)}%"
    limiet = status.get("chargeLimit")
    if soc is None or limiet is None or soc >= limiet:
        return None, "doel bereikt of onbekend"
    if in_blok:
        if status.get("charging"):
            return None, "laadt al in een slim uur"
        return "charging-start", "slim uur is begonnen"
    if status.get("charging"):
        return "charging-stop", "buiten de slimme uren"
    if (
        naam == "leap"
        and status.get("limietVerlaagd") is not True
        and isinstance(soc, (int, float))
        and not isinstance(soc, bool)
        and int(soc) >= 50
    ):
        return "cap-limit", f"limiet preventief op {int(soc)}% (buiten slim uur)"
    return None, "buiten de slimme uren"


def voer_commando(naam, actie):
    omgeving = dict(os.environ)
    omgeving["ACTIE"] = actie
    try:
        resultaat = subprocess.run(
            [sys.executable, COMMAND_SCRIPTS[naam]],
            env=omgeving,
            capture_output=True,
            text=True,
            timeout=480,
        )
    except subprocess.TimeoutExpired:
        return False, "timeout"
    if resultaat.stdout:
        print(resultaat.stdout.strip())
    uitvoer = (resultaat.stdout or "") + (resultaat.stderr or "")
    regels = [regel for regel in uitvoer.strip().splitlines() if regel.strip()]
    samenvatting = regels[-1] if regels else f"exit {resultaat.returncode}"
    return resultaat.returncode == 0, samenvatting


def ververs_status(naam):
    try:
        resultaat = subprocess.run(
            [sys.executable, STATUS_SCRIPTS[naam]],
            capture_output=True,
            text=True,
            timeout=180,
        )
        if resultaat.stdout:
            print(resultaat.stdout.strip())
        if resultaat.returncode != 0 and resultaat.stderr:
            print(f"Status-script {naam} exit {resultaat.returncode}: {resultaat.stderr.strip()[-300:]}")
    except subprocess.TimeoutExpired:
        print(f"Status-script {naam} duurde langer dan 180s; val terug op evt. oudere status")
    # Bij timeout/fout lezen we bewust de laatst bekende status: een oude
    # status is betrouwbaarder dan geen status (de app toont dan 'stale').
    return load_json(STATUS_FILES[naam])


def main():
    state = {k: dict(v) if isinstance(v, dict) else v for k, v in DEFAULTS.items()}
    opgeslagen = load_json(STATE_FILE) or {}
    for sleutel in ("slim", "powerKw", "capKwh", "eindtijd", "prioriteit", "laatsteSoc", "laatsteLimiet", "laatsteSlimStop", "laatsteSlimStopSoc", "limietHerstel", "appLaden", "teLangzaam", "laadblokken"):
        if isinstance(opgeslagen.get(sleutel), dict):
            state[sleutel] = {**state[sleutel], **opgeslagen[sleutel]}
    if isinstance(opgeslagen.get("minSoc"), dict):
        for naam in ("leap", "tesla"):
            w = opgeslagen["minSoc"].get(naam)
            ondergrens = 50 if naam == "leap" else 5
            if isinstance(w, (int, float)) and not isinstance(w, bool) and ondergrens <= w <= 100:
                state["minSoc"][naam] = int(w)
    elif isinstance(opgeslagen.get("minSoc"), (int, float)) and not isinstance(opgeslagen.get("minSoc"), bool):
        oud = opgeslagen["minSoc"]
        if 5 <= oud <= 100:
            state["minSoc"] = {"leap": 50, "tesla": int(oud)}

    actieve_autos = [naam for naam in CARS if (state.get("slim") or {}).get(naam)]
    for naam in CARS:
        if naam not in actieve_autos:
            state.setdefault("laadblokken", {})[naam] = {"uren": [], "melding": "", "nodig": None}
    if not actieve_autos:
        print("Slim laden staat voor beide auto's uit; niets te doen")
        if opgeslagen.get("laadblokken") != state.get("laadblokken"):
            state["updatedAt"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            save_json(STATE_FILE, state)
            print("slim-state.json bijgewerkt (laadblokken gewist)")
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
        uren_lijst, melding, nodig = blok_voor_auto(naam, state, punten, nu, status)
        state.setdefault("laadblokken", {})[naam] = {
            "uren": [int(u.timestamp() * 1000) for u in uren_lijst],
            "melding": melding,
            "nodig": nodig,
        }
        if melding:
            print(f"{label}: {melding}")
        if uren_lijst:
            prijzen = {p["start"]: p["price"] for p in punten}
            gem = sum(prijzen[u] for u in uren_lijst) / len(uren_lijst)
            tekst = ", ".join(klok(u) for u in uren_lijst)
            print(
                f"{label}: laaduren {tekst} "
                f"({len(uren_lijst)} uur, gem. {gem:.4f} EUR/kWh)"
            )
        actie, reden = beslis(naam, status, state, uren_lijst, nu)
        print(f"{label}: {reden}")
        if status:
            if status.get("soc") is not None:
                state.setdefault("laatsteSoc", {})[naam] = status["soc"]
            if status.get("chargeLimit") is not None:
                state.setdefault("laatsteLimiet", {})[naam] = status["chargeLimit"]
            klaar = (
                status.get("soc") is not None
                and status.get("chargeLimit") is not None
                and status["soc"] >= status["chargeLimit"]
            )
            if klaar or status.get("plugged") is not True:
                if state.setdefault("appLaden", {}).get(naam):
                    state["appLaden"][naam] = False
                    # slim-laden cyclus eindigde (doel bereikt / losgekoppeld): eind-SOC + tijd bewaren
                    state.setdefault("laatsteSlimStop", {})[naam] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                    if status.get("soc") is not None:
                        state.setdefault("laatsteSlimStopSoc", {})[naam] = status["soc"]
        waarschuwing = te_langzaam_melding(naam, status, state, nu)
        state.setdefault("teLangzaam", {})[naam] = waarschuwing
        if waarschuwing:
            print(f"{label}: waarschuwing {waarschuwing}")
        if actie:
            print(f"  -> {actie} versturen...")
            gelukt, samenvatting = voer_commando(naam, actie)
            print(f"  -> {'gelukt' if gelukt else 'mislukt'}: {samenvatting}")
            if gelukt:
                acties_gedaan = True
                if actie == "charging-stop":
                    state.setdefault("laatsteSlimStop", {})[naam] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                    if status.get("soc") is not None:
                        state.setdefault("laatsteSlimStopSoc", {})[naam] = status["soc"]
                    if state.setdefault("appLaden", {}).get(naam):
                        state["appLaden"][naam] = False
                elif actie == "charging-start":
                    state.setdefault("appLaden", {})[naam] = True
                nieuwe_status = ververs_status(naam)
                if nieuwe_status is not None:
                    status = nieuwe_status
                    gewijzigde_status = True

    # Het commando-script kan tussendoor limietHerstel in slim-state.json hebben
    # gezet (stop) of gewist (start); de schijfversie wint voor die sleutel.
    schijf = load_json(STATE_FILE) or {}
    state["limietHerstel"] = {
        "leap": (schijf.get("limietHerstel") or {}).get("leap"),
        "tesla": (schijf.get("limietHerstel") or {}).get("tesla"),
    }
    if gewijzigde_status or acties_gedaan or opgeslagen.get("laadblokken") != state.get("laadblokken"):
        state["updatedAt"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        save_json(STATE_FILE, state)
        print("slim-state.json bijgewerkt")
    return 0


if __name__ == "__main__":
    sys.exit(main())
