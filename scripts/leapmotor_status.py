import json
import os
import sys
from datetime import datetime, timedelta, timezone

from leapmotor_api import LeapmotorApiClient

from thuis_check import is_thuis
import thuis_check

STATUS_FILE = "leap-status.json"
SLIM_STATE = "slim-state.json"

# chargeState-waarden die alleen voorkomen als er een kabel in zit:
# 1=CHARGING, 2=FINISH, 4=SETTING, 6=PAUSE
CHARGE_STATE_PLUGGED = {1, 2, 4, 6}

# Als de auto langer dan dit geen eigen data stuurt (collectTime), beschouwen
# we hem als slapend: de app toont dan de laatst bekende data + "Slaapt".
SLAAP_GRENS = timedelta(minutes=90)


def iso_dt(waarde):
    """collectTime (datetime of string) naar ISO-8601; None als onbekend."""
    if isinstance(waarde, datetime):
        # naive datetime = UTC (zelfde aanname als slaapt()); zonder offset leest de app het als lokale tijd
        moment = waarde if waarde.tzinfo else waarde.replace(tzinfo=timezone.utc)
        return moment.isoformat(timespec="seconds")
    if isinstance(waarde, str):
        try:
            dt = datetime.fromisoformat(waarde)
            # collectTime komt uit de API als UTC-zonder-offset; naive waarden als UTC labelen,
            # anders leest new Date() in de app de tijd als lokale tijd (een uur te vroeg in NL)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.isoformat(timespec="seconds")
        except ValueError:
            return None
    return None


def slaapt(collect_time):
    if isinstance(collect_time, datetime):
        moment = collect_time if collect_time.tzinfo else collect_time.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - moment) > SLAAP_GRENS
    return False


def herstel_limiet_uit_state():
    """Tijdens een limiet-stop staat het plan-doel kunstmatig op de actuele SOC
    (de C10 negeert stop_charging, dus stoppen gaat via limiet = SOC). Zolang
    de oorspronkelijke limiet in slim-state.json wacht op herstel, rapporteren
    we die als chargeLimit zodat app en slim-logica het echte laaddoel zien
    en niet denken dat het doel bereikt is."""
    try:
        with open(SLIM_STATE, encoding="utf-8") as handle:
            state = json.load(handle)
    except (OSError, ValueError):
        return None
    waarde = (state.get("limietHerstel") or {}).get("leap")
    if isinstance(waarde, bool) or not isinstance(waarde, (int, float)):
        return None
    return int(waarde)


def _int_waarde(waarde, standaard=0):
    try:
        return int(waarde)
    except (TypeError, ValueError):
        return standaard


def bereken_plugged(status, battery):
    """Robuuste kabel-check: signaal 47 (acInputSlowCharge) hangt vast op 1 na een
    AC-sessie en is onbetrouwbaar. Gebruik dcInputFastCharge (1197) en chargeState;
    beide zijn alleen actief met kabel erin. Kabel eruit -> state terug naar 0."""
    parked = bool(getattr(status, "is_parked", False))
    dc = _int_waarde(getattr(battery, "dc_input_fast_charge", None))
    state = _int_waarde(getattr(battery, "charge_state", None), standaard=None)
    return parked and (dc == 1 or state in CHARGE_STATE_PLUGGED)


def verzamel_status(client, vehicle=None, pas_herstel_limiet_toe=True):
    if vehicle is None:
        vehicles = client.get_vehicle_list()
        if not vehicles:
            print("Geen voertuigen gevonden in dit account")
            return None
        vehicle = vehicles[0]
    status = client.get_vehicle_status(vehicle)
    try:
        schedule = client.get_charge_schedule(vehicle.vin)
    except Exception:
        schedule = None
    battery = getattr(status, "battery", None)
    raw_config3 = None
    try:
        raw = client.get_vehicle_raw_status(vehicle)
        data = raw.get("data") if isinstance(raw, dict) and isinstance(raw.get("data"), dict) else raw
        cfg = data.get("config") if isinstance(data, dict) else None
        if isinstance(cfg, dict):
            raw_config3 = cfg.get("3")
        print(f"Ruwe status data keys: {sorted(data.keys()) if isinstance(data, dict) else type(data)}")
        if isinstance(raw_config3, dict):
            print(f"config.3 (laadplan raw): {json.dumps(raw_config3, default=str)[:400]}")
        else:
            print(f"config.3 afwezig; config keys: {sorted(cfg.keys()) if isinstance(cfg, dict) else cfg}")
    except Exception as fout:
        print(f"raw status ophalen mislukt: {fout}")
    print(
        "Ruwe laadvelden: "
        f"acInputSlowCharge={getattr(battery, 'ac_input_slow_charge', None)} "
        f"dcInputFastCharge={getattr(battery, 'dc_input_fast_charge', None)} "
        f"chargeState={getattr(battery, 'charge_state', None)} "
        f"collectTime={getattr(status, 'collect_time', None)} "
        f"socSetting={getattr(battery, 'soc_setting', None)} "
        f"planChargesocSetting={(schedule or {}).get('chargesocSetting')} "
        f"planPercent={(schedule or {}).get('percent')} "
        f"bibliotheek_plugged={bool(getattr(status, 'is_plugged', False))} "
        f"robuust_plugged={bereken_plugged(status, battery)}"
    )
    model = getattr(vehicle, "car_type", None) or "Leapmotor"
    driving = getattr(status, "driving", None)
    speed = getattr(driving, "speed", None) if driving else None
    locatie = getattr(status, "location", None)
    lat = getattr(locatie, "latitude", None)
    lon = getattr(locatie, "longitude", None)
    thuis = is_thuis(lat, lon)
    print(
        "Thuis-detectie: "
        f"thuis-punt ingesteld={thuis_check.thuis_punt() is not None} "
        f"locatie door auto={getattr(locatie, 'latitude', None) is not None} thuis={thuis}"
    )
    payload = {
        "vehicle": model,
        "soc": getattr(battery, "soc", None),
        "rangeKm": getattr(battery, "expected_mileage", None),
        "charging": bool(getattr(status, "is_charging", False)),
        "plugged": bereken_plugged(status, battery),
        "powerKw": getattr(battery, "charging_power_kw", None),
        "restLaadtijdMin": getattr(battery, "charge_remain_time", None),
        "chargeLimit": (schedule or {}).get("chargesoc"),
        "rawChargeLimit": (schedule or {}).get("chargesoc"),
        "socSetting": (
            getattr(battery, "soc_setting", None)
            or (raw_config3 or {}).get("chargesocSetting")
            or (raw_config3 or {}).get("percent")
            or (schedule or {}).get("percent")
        ),
        "driving": bool(getattr(status, "is_driving", False)),
        "parked": bool(getattr(status, "is_parked", False)),
        "speedKmh": speed,
        "thuis": thuis,
        # Coördinaten afgerond op ~1 km: genoeg voor plaatsnaam, niet exact adres
        "lat": round(float(lat), 2) if isinstance(lat, (int, float)) else None,
        "lon": round(float(lon), 2) if isinstance(lon, (int, float)) else None,
        # dataTimestamp = moment waarop de auto zelf deze data genereerde
        # (collectTime); bij slapende auto is dit veel ouder dan updatedAt
        "dataTimestamp": iso_dt(getattr(status, "collect_time", None)),
        "asleep": slaapt(getattr(status, "collect_time", None)),
        "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    herstel = herstel_limiet_uit_state() if pas_herstel_limiet_toe else None
    if herstel is not None:
        payload["chargeLimit"] = herstel
        raw_limiet = (schedule or {}).get("chargesoc")
        # limietVerlaagd ALLEEN als het plan-doel van de auto écht lager staat dan
        # het te herstellen doel (limiet-stop: cap = actuele SOC < origineel doel).
        # Bij handmatig set-charging-limit staat chargesoc op de handmatige waarde
        # (>= herstel); dan is het limiet NIET verlaagd en moet slim_charging.py de
        # preventieve cap-limit gewoon blijven toepassen.
        if (
            isinstance(raw_limiet, (int, float))
            and not isinstance(raw_limiet, bool)
            and int(raw_limiet) < herstel
        ):
            payload["limietVerlaagd"] = True
            print(
                f"Limiet-stop actief: plan-doel {int(raw_limiet)}% < herstel-limiet {herstel}%; "
                f"doel getoond als {herstel}%"
            )
        else:
            print(
                f"Handmatig limiet {raw_limiet}% (herstel {herstel}% in state); "
                f"limietVerlaagd blijft False"
            )
    return payload


def schrijf_status(payload, bestand=STATUS_FILE):
    # geen locatie deze run: val terug op laatst bekende thuis/locatie
    if payload.get("thuis") is None:
        try:
            with open(bestand, encoding="utf-8") as handle:
                vorige = json.load(handle)
            if vorige.get("thuis") is not None:
                payload["thuis"] = vorige["thuis"]
                payload["lat"] = vorige.get("lat", payload.get("lat"))
                payload["lon"] = vorige.get("lon", payload.get("lon"))
                print(f"Thuis overgenomen uit vorige status: {payload['thuis']}")
        except (OSError, ValueError):
            pass
    with open(bestand, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    print(f"Status opgeslagen: SOC {payload['soc']}%")


def main():
    username = os.environ.get("LEAPMOTOR_USERNAME")
    password = os.environ.get("LEAPMOTOR_PASSWORD")
    if not username or not password:
        print("LEAPMOTOR_USERNAME of LEAPMOTOR_PASSWORD niet ingesteld; overslaan")
        return 0

    client = LeapmotorApiClient(
        username=username,
        password=password,
        app_cert_path="certs/app_cert.pem",
        app_key_path="certs/app_key.pem",
    )
    try:
        client.login()
        payload = verzamel_status(client)
        if payload is None:
            return 1
    finally:
        client.close()

    schrijf_status(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
