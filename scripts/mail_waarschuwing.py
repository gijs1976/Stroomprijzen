#!/usr/bin/env python3
"""E-mailwaarschuwing: stuur een mail als een auto laadt buiten een slimme
laadsessie om, in een uur dat duurder is dan (dagminimum + 10%), terwijl de
thuisaccu onder 20% zit.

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
ACCU_FILE = "accu-status.json"
STATUS_FILES = {"leap": "leap-status.json", "tesla": "tesla-status.json"}
CARS = ("leap", "tesla")

PRIJS_GRENS_FACTOR = 1.10  # duurder dan dagminimum + 10%
ACCU_GRENS = 20.0  # procent
ACCU_MAX_OUDER_MIN = 60  # minuten; oudere accustatus -> geen mail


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


def accu_soc(accustatus, nu):
    if not accustatus or not isinstance(accustatus.get("soc"), (int, float)):
        return None
    gemeten = accustatus.get("gemetenOp") or accustatus.get("updatedAt")
    if gemeten:
        try:
            moment = datetime.fromisoformat(gemeten.replace("Z", "+00:00"))
            if (nu - moment).total_seconds() > ACCU_MAX_OUDER_MIN * 60:
                return None  # status te oud om betrouwbaar te zijn
        except ValueError:
            return None
    return float(accustatus["soc"])


def eur(waarde):
    return f"€{waarde:.3f}".replace(".", ",")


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

    accu = accu_soc(load_json(ACCU_FILE), nu)
    regels = []
    ladende_autos = []
    for naam in CARS:
        status = load_json(STATUS_FILES[naam]) or {}
        if laadt_buiten_slim(naam, status, state, uur_start_ms):
            label = status.get("vehicle") or naam
            soc = status.get("soc")
            soc_txt = f", SOC {soc:g}%" if isinstance(soc, (int, float)) else ""
            ladende_autos.append(f"{label}{soc_txt}")
            regels.append(f"{label} laadt buiten een slim blok{soc_txt}")

    if not ladende_autos:
        return False, ["Geen auto laadt buiten een slim blok"]
    if not (huidig > grens):
        return False, [
            f"Ladende auto(s) {', '.join(ladende_autos)}, maar huidig uur {eur(huidig)}/kWh "
            f"is niet boven de grens {eur(grens)}/kWh (dagminimum {eur(minimum)}/kWh +10%)"
        ]
    if accu is None or not (accu < ACCU_GRENS):
        accu_txt = "onbekend/te oud" if accu is None else f"{accu:g}%"
        return False, [f"Thuisaccu {accu_txt} is niet onder {ACCU_GRENS:g}%"]

    lokale_tijd = nu.astimezone(TZ).strftime("%H:%M")
    regels.insert(
        0,
        f"{lokale_tijd}: {', '.join(ladende_autos)} laden buiten een slimme laadsessie in een uur van "
        f"{eur(huidig)}/kWh (dagminimum {eur(minimum)}/kWh, grens {eur(grens)}/kWh) "
        f"terwijl de thuisaccu op {accu:g}% zit.",
    )
    return True, regels


def verstuur_mail(regels, onderwerp="Stroomprijzen: auto laadt in een duur uur met lage thuisaccu"):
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
