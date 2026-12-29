#!/usr/bin/env python3
"""E-mailwaarschuwing: stuur een mail als ALLE condities gelden:
1. een auto laadt buiten een slimme laadsessie om;
2. het huidige uur is duurder dan dagminimum + 10%;
3. de thuisaccu kan de auto niet vullen tot het gewenste SOC: de benodigde
   energie (doel - hudig SOC) x accucapaciteit van de auto is groter dan het
   HUIDIGE bruikbare accu-vermogen: 48,2 kWh nominaal x 90% (verlies)
   x (huidige accu-SOC - 5%). Bij 100% SOC = 43,38 kWh bruikbaar.

Draait elke 15 minuten via de workflow "Mail waarschuwing". De mail wordt
edge-triggered verstuurd: één keer per episode (bij het true worden van de
conditie), pas opnieuw als de conditie eerst weer false is geweest. State
staat in mail-state.json.

Secrets (omgeving): SMTP_HOST, SMTP_PORT (default 587; 465 = SSL), SMTP_USER,
SMTP_PASS, MAIL_FROM, MAIL_TO (kommagescheiden e-mailadressen).
"""

import json
import os
import smtplib
import sys
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from slim_charging import TZ, haal_prijzen

STATE_FILE = "mail-state.json"
SLIM_STATE_FILE = "slim-state.json"
CARS = ("leap", "tesla")

PRIJS_GRENS_FACTOR = 1.10  # duurder dan dagminimum + 10%
ACCU_CAP_KWH = 48.2  # nominaal accu-vermogen (Balans Batterij)
ACCU_VERLIES_PCT = 10.0  # verlies door batterij + omvormer (inefficiëntie)
ACCU_MIN_ONTLADEN_PCT = 5.0  # accu ontlaadt nooit verder dan 5%
ACCU_MAX_OUDER_MIN = 60  # minuten; oudere accustatus -> geen warning

STATUS_FILES = {"leap": "actual/c10.json", "tesla": "tesla-status.json"}
ACCU_FILE = "accu-status.json"


def accu_soc(accustatus, nu):
    """Huidige accu-SOC, of None als onbekend/te oud."""
    if not accustatus or not isinstance(accustatus.get("soc"), (int, float)):
        return None
    gemeten = accustatus.get("gemetenOp") or accustatus.get("updatedAt")
    if gemeten:
        try:
            moment = datetime.fromisoformat(gemeten.replace("Z", "+00:00"))
            if (nu - moment).total_seconds() > ACCU_MAX_OUDER_MIN * 60:
                return None
        except ValueError:
            return None
    return float(accustatus["soc"])


def accu_usable_kwh(accu_soc_pct):
    """Huidig bruikbaar accu-vermogen: 48,2 kWh nominaal x 90% (verlies)
    x (SOC - 5%), min 0. Bij 100% SOC = 43,38 kWh."""
    return max(
        0.0,
        ACCU_CAP_KWH * (100.0 - ACCU_VERLIES_PCT) / 100.0
        * (accu_soc_pct - ACCU_MIN_ONTLADEN_PCT) / 100.0,
    )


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


def laadt_buiten_slim(naam, status, state, uur_start_ms):
    """True als de auto laadt en dat niet binnen een slim laadblok valt."""
    if not (status or {}).get("charging"):
        return False
    if (status or {}).get("asleep"):
        return False
    slim_aan = (state.get("slim") or {}).get(naam) is True
    blokken = ((state.get("laadblokken") or {}).get(naam) or {}).get("uren") or []
    in_blok = slim_aan and uur_start_ms in blokken
    return not in_blok


def huidig_uur_prijs(punten, nu):
    for p in punten:
        if p["start"] <= nu < p["start"] + timedelta(hours=1):
            return p["price"]
    return None


def dag_minimum(punten, nu):
    vandaag = nu.astimezone(TZ).date()
    prijzen = [p["price"] for p in punten if p["start"].astimezone(TZ).date() == vandaag]
    return min(prijzen) if prijzen else None


def accu_voldoende_voor(naam, status, state, usable_kwh):
    """True als de thuisaccu de auto NIET kan vullen tot doel-SOC (nodig > usable).
    Bij ontbrekende gegevens (soc/doel/capaciteit) geen warning (false)."""
    soc = status.get("soc")
    doel = status.get("chargeLimit")
    cap = (state.get("capKwh") or {}).get(naam)
    if soc is None or doel is None or not cap:
        return False, 0.0
    nodig = max(0.0, (float(doel) - float(soc)) / 100.0 * float(cap))
    return nodig > usable_kwh, nodig


def eur(waarde):
    return f"€{waarde:.3f}".replace(".", ",")


def state_voor_auto(naam, status, state):
    if naam != "leap":
        return state
    decision = (status or {}).get("slimDecision") or {}
    return {
        **state,
        "laadblokken": {
            **(state.get("laadblokken") or {}),
            "leap": decision.get("laadblokken") or {"uren": []},
        },
    }


def check(nu=None):
    """Geeft (getriggerd, meldingsregels) terug op basis van de huidige bestanden."""
    nu = nu or datetime.now(timezone.utc)
    state = load_json(SLIM_STATE_FILE) or {}
    uur_start = nu.replace(minute=0, second=0, microsecond=0)
    uur_start_ms = int(uur_start.timestamp() * 1000)

    try:
        punten = haal_prijzen()
    except Exception as fout:
        return False, [f"Stroomprijzen ophalen mislukt: {fout}"]

    huidig = huidig_uur_prijs(punten, nu)
    minimum = dag_minimum(punten, nu)
    if huidig is None or minimum is None:
        return False, ["Geen huidig uur of dagminimum gevonden in prijzen"]
    grens = minimum * PRIJS_GRENS_FACTOR

    accu_pct = accu_soc(load_json(ACCU_FILE), nu)
    if accu_pct is None:
        return False, ["Accu-SOC onbekend of te oud; geen warning"]
    usable = accu_usable_kwh(accu_pct)
    regels = []
    for naam in CARS:
        status = load_json(STATUS_FILES[naam]) or {}
        car_state = state_voor_auto(naam, status, state)
        if not laadt_buiten_slim(naam, status, car_state, uur_start_ms):
            continue
        onvoldoende, nodig = accu_voldoende_voor(naam, status, car_state, usable)
        if not onvoldoende:
            continue
        label = status.get("vehicle") or naam
        soc = status.get("soc")
        doel = status.get("chargeLimit")
        regels.append(
            f"{label} (SOC {float(soc):g}%, doel {float(doel):g}%) laadt buiten een slim blok; "
            f"tot doel laden kost ca. {nodig:.1f} kWh, meer dan het huidige bruikbare "
            f"accu-vermogen van {usable:.1f} kWh"
        )

    if not regels:
        return False, ["Geen auto laadt buiten een slim blok met onvoldoende accu-capaciteit"]
    if not (huidig > grens):
        return False, [
            f"Huidig uur {eur(huidig)}/kWh is niet boven de grens {eur(grens)}/kWh "
            f"(dagminimum {eur(minimum)}/kWh +10%)"
        ]

    lokale_tijd = nu.astimezone(TZ).strftime("%H:%M")
    regels.insert(
        0,
        f"{lokale_tijd}: {len(regels)} auto('s) laden buiten een slimme laadsessie in een uur van "
        f"{eur(huidig)}/kWh (dagminimum {eur(minimum)}/kWh, grens {eur(grens)}/kWh) "
        f"terwijl de thuisaccu de auto niet kan vullen tot doel-SOC.",
    )
    return True, regels


def verstuur_mail(regels, onderwerp="Stroomprijzen: auto laadt in een duur uur en de thuisaccu kan niet volladen"):
    host = os.environ.get("SMTP_HOST")
    poort = int(os.environ.get("SMTP_PORT") or 587)
    user = os.environ.get("SMTP_USER")
    wachtwoord = os.environ.get("SMTP_PASS")
    afzender = os.environ.get("MAIL_FROM")
    ontvangers = [a.strip() for a in (os.environ.get("MAIL_TO") or "").split(",") if a.strip()]
    if not (host and user and wachtwoord and afzender and ontvangers):
        print("SMTP-secrets (SMTP_HOST/SMTP_USER/SMTP_PASS/MAIL_FROM/MAIL_TO) niet (volledig) ingesteld; mail niet verstuurd")
        return None  # niet geconfigureerd: geen fout, ook geen state-wijziging

    msg = EmailMessage()
    msg["Subject"] = onderwerp
    msg["From"] = afzender
    msg["To"] = ", ".join(ontvangers)
    msg.set_content(
        "Er is een e-mailwaarschuwing afgegaan vanuit de Stroomprijzen-app:\n\n"
        + "\n".join(f"- {regel}" for regel in regels)
        + "\n\nDit bericht wordt één keer per episode verstuurd (pas opnieuw als de situatie eerst is resolved)."
    )
    try:
        if poort == 465:
            server = smtplib.SMTP_SSL(host, poort, timeout=30)
        else:
            server = smtplib.SMTP(host, poort, timeout=30)
            server.starttls()
        with server:
            server.login(user, wachtwoord)
            server.send_message(msg)
    except Exception as fout:
        print(f"Mail versturen mislukt: {fout}")
        return False
    print(f"Mail verstuurd naar {', '.join(ontvangers)} via {host}:{poort}")
    return True


def main():
    nu = datetime.now(timezone.utc)
    if os.environ.get("MAIL_TEST") in ("1", "true", "True"):
        # Handmatige testmail (workflow_dispatch-input), ongeacht de condities
        regels = [
            f"Testmail vanuit de Stroomprijzen-app, verstuurd op {nu.astimezone(TZ).strftime('%d-%m-%Y %H:%M')} NL-tijd.",
            "Als je deze mail ontvangt, werken de SMTP-secrets correct.",
        ]
        resultaat = verstuur_mail(regels, onderwerp="Stroomprijzen: testmail")
        if resultaat is None:
            return 0
        return 0 if resultaat else 1

    getriggerd, regels = check(nu)
    for regel in regels:
        print(regel)

    state = load_json(STATE_FILE) or {}
    actief = state.get("actief") is True

    if not getriggerd:
        if actief:
            state = {"actief": False, "verzondenOp": None}
            save_json(STATE_FILE, state)
            print("Conditie niet meer true; mail-state gereset (episode voorbij)")
        return 0

    if actief:
        print("Conditie true, maar er is al een mail voor deze episode verstuurd; geen nieuwe mail")
        return 0

    resultaat = verstuur_mail(regels)
    if resultaat is None:
        return 0  # SMTP niet geconfigureerd; volgende run opnieuw proberen
    if resultaat:
        state = {
            "actief": True,
            "verzondenOp": nu.astimezone(timezone.utc).isoformat(timespec="seconds"),
        }
        save_json(STATE_FILE, state)
        print("mail-state.json bijgewerkt (episode actief)")
        return 0
    # Mail mislukt: state ongemoeid laten -> volgende run opnieuw proberen
    return 1


if __name__ == "__main__":
    sys.exit(main())
