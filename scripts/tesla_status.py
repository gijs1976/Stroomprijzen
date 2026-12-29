import json
import os
import sys
from datetime import datetime, timezone

from tesla_token import FLEET_BASE, acquire, json_request
from thuis_check import is_thuis
import thuis_check

STATUS_FILE = "tesla-status.json"
# Sidecar met de laatste ECHTE (niet-slapende) status: bij een slapende auto
# merge't asleep_status hieruit, zodat soc/balk/tekst gevuld blijven. De
# workflow commit dit bestand samen met tesla-status.json.
LAATST_REAL_FILE = "tesla-laatst-real.json"
MIJL_NAAR_KM = 1.609344
VEHICLE_DATA_URL = "{FLEET_BASE}/api/1/vehicles/{vin}/vehicle_data"


def iso_ms(waarde):
    """Tesla charge_state.timestamp (epoch ms) naar ISO-8601; None als onbekend."""
    if isinstance(waarde, (int, float)) and not isinstance(waarde, bool) and waarde > 0:
        return datetime.fromtimestamp(waarde / 1000, timezone.utc).isoformat(timespec="seconds")
    return None


def build_status(data, display_name, vin):
    charge = (data.get("charge_state") or {})
    drive = (data.get("drive_state") or {})
    charging_state = charge.get("charging_state") or "Disconnected"
    speed_mph = drive.get("speed")
    speed_kmh = round(speed_mph * MIJL_NAAR_KM, 1) if speed_mph else 0.0
    driving = bool(speed_mph)
    # Alleen ideal_battery_range gebruiken (meest conservatief). Als die
    # ontbreekt -> None; de app rekent dan zelf soc x 3.4 (geen andere backup).
    range_miles = charge.get("ideal_battery_range")
    locatie = data.get("location_data") or {}
    lat = locatie.get("latitude")
    if lat is None:
        lat = drive.get("latitude")
    lon = locatie.get("longitude")
    if lon is None:
        lon = drive.get("longitude")
    thuis = is_thuis(lat, lon)
    print(
        "Thuis-detectie: "
        f"thuis-punt ingesteld={thuis_check.thuis_punt() is not None} "
        f"locatie door auto={lat is not None} thuis={thuis}"
    )
    return {
        "vehicle": display_name or "Tesla",
        "vin": vin,
        "soc": charge.get("battery_level"),
        "rangeKm": round(range_miles * MIJL_NAAR_KM) if range_miles else None,
        "charging": charging_state in ("Charging", "Starting"),
        "plugged": charging_state != "Disconnected",
        "laadstaat": charging_state,
        "powerKw": float(charge.get("charger_power") or 0.0),
        "restLaadtijdUur": charge.get("time_to_full_charge"),
        "driving": driving,
        "parked": not driving,
        "speedKmh": speed_kmh,
        "chargeLimit": charge.get("charge_limit_soc"),
        "thuis": thuis,
        # Coördinaten afgerond op ~1 km: genoeg voor plaatsnaam, niet exact adres
        "lat": round(float(lat), 2) if isinstance(lat, (int, float)) else None,
        "lon": round(float(lon), 2) if isinstance(lon, (int, float)) else None,
        "cable": charge.get("conn_charge_cable") or "",
        "geplandAan": bool(charge.get("scheduled_charging_pending")),
        "geplandStart": charge.get("scheduled_charging_start_time"),
        "asleep": False,
        # dataTimestamp = moment waarop de auto zelf deze data genereerde
        "dataTimestamp": iso_ms(charge.get("timestamp")),
        "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def asleep_status(display_name, vin, vorige=None):
    """Slapende auto: neem de laatst bekende status als basis, zodat de app
    balk + tekst normaal kan tonen met de laatst beschikbare data. Alleen
    updatedAt (fetch-tijd) is vers; dataTimestamp blijft de oude data-tijd."""
    base = dict(vorige) if isinstance(vorige, dict) else {}
    oude_data_ts = base.get("dataTimestamp") or base.get("updatedAt")
    base.update({
        "vehicle": display_name or base.get("vehicle") or "Tesla",
        "vin": vin or base.get("vin"),
        "asleep": True,
        "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    })
    base["dataTimestamp"] = base.get("dataTimestamp") or oude_data_ts
    for key, val in {
        "soc": None, "rangeKm": None, "charging": False, "plugged": None,
        "laadstaat": "Disconnected", "powerKw": 0.0, "restLaadtijdUur": None,
        "driving": False, "parked": None, "speedKmh": 0.0, "chargeLimit": None,
        "thuis": None, "lat": None, "lon": None, "cable": "",
        "geplandAan": False, "geplandStart": None,
    }.items():
        base.setdefault(key, val)
    return base


def sessie_uit_bestanden():
    """Hergebruik het access-token dat de token-stap van deze job al ophaalde,
    zodat het refresh-token niet (nogmaals) verbruikt en geroteerd wordt."""
    try:
        with open("tesla-token.txt") as handle:
            access_token = handle.read().strip()
        with open("tesla-vin.txt") as handle:
            vin = handle.read().strip()
    except OSError:
        return None
    if not access_token or not vin:
        return None
    display_name = None
    try:
        with open("tesla-name.txt") as handle:
            display_name = handle.read().strip() or None
    except OSError:
        pass
    vehicle_id = ""
    try:
        with open("tesla-id.txt") as handle:
            vehicle_id = handle.read().strip()
    except OSError:
        pass
    return {
        "access_token": access_token,
        "vin": vin,
        "display_name": display_name,
        "vehicle_id": vehicle_id,
    }


def main():
    session = sessie_uit_bestanden()
    if session:
        print("Access-token hergebruikt uit tesla-token.txt; refresh-token niet verbruikt")
    else:
        session = acquire()
    if not session:
        print("Geen Tesla-sessie beschikbaar; status niet opgehaald")
        return 1
    access_token = session["access_token"]
    vin = session["vin"]
    if not vin:
        print("Geen voertuig gevonden in het Tesla-account")
        return 1

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }
    vehicle_data_url = VEHICLE_DATA_URL.format(FLEET_BASE=FLEET_BASE, vin=vin)
    status, data = json_request(vehicle_data_url, headers=headers)
    response = data.get("response") or {}
    if status == 200:
        print(
            f"Voertuig-state={response.get('state')} "
            f"granular_access={response.get('granular_access')} "
            f"drive_state={'drive_state' in response} "
            f"locatie_in_drive_state={(response.get('drive_state') or {}).get('latitude') is not None}"
        )
    if status in (408, 423) or (
        status == 200 and (not response or "charge_state" not in response)
    ):
        print("Voertuig slaapt; geen actuele data opgevraagd")
        # merge vanaf de laatste échte status (sidecar); pas als die ontbreekt
        # terugvallen op tesla-status.json zelf
        vorige = None
        for bron in (LAATST_REAL_FILE, STATUS_FILE):
            try:
                with open(bron, encoding="utf-8") as handle:
                    vorige = json.load(handle)
                break
            except (OSError, ValueError):
                vorige = None
        status_json = asleep_status(session.get("display_name"), vin, vorige)
    elif status != 200:
        print(f"Voertuigdata ophalen mislukt: status {status}: {json.dumps(data)[:300]}")
        return 1
    else:
        status_json = build_status(data["response"], session.get("display_name"), vin)
        if status_json.get("thuis") is None:
            loc_status, loc_data = json_request(
                f"{vehicle_data_url}?endpoints=location_data", headers=headers
            )
            loc_response = loc_data.get("response") or {}
            locatie = loc_response.get("location_data") or {}
            lat = locatie.get("latitude")
            lon = locatie.get("longitude")
            if lat is None or lon is None:
                drive_loc = loc_response.get("drive_state") or {}
                lat = drive_loc.get("latitude")
                lon = drive_loc.get("longitude")
                if lat is not None and lon is not None:
                    print("Locatie gevonden in drive_state van de location_data-call")
            if lat is not None and lon is not None:
                status_json["thuis"] = is_thuis(lat, lon)
                status_json["lat"] = round(float(lat), 2)
                status_json["lon"] = round(float(lon), 2)
                print(f"Thuis via aparte location_data-call: {status_json['thuis']}")
            else:
                print(
                    f"location_data-call gaf status {loc_status}; "
                    f"blokken={sorted(loc_response.keys())} "
                    f"granular_access={loc_response.get('granular_access')}"
                )

    # geen locatie deze run (bv. slaapstand): val terug op laatst bekende thuis/locatie
    if status_json.get("thuis") is None:
        try:
            with open(STATUS_FILE, encoding="utf-8") as handle:
                vorige = json.load(handle)
            if vorige.get("thuis") is not None:
                status_json["thuis"] = vorige["thuis"]
                status_json["lat"] = vorige.get("lat", status_json.get("lat"))
                status_json["lon"] = vorige.get("lon", status_json.get("lon"))
                print(f"Thuis overgenomen uit vorige status: {status_json['thuis']}")
        except (OSError, ValueError):
            pass

    with open(STATUS_FILE, "w") as handle:
        json.dump(status_json, handle, indent=2)
    if not status_json.get("asleep"):
        # awake: dit is de nieuwe 'laatst bekende echte data' voor slapende runs
        with open(LAATST_REAL_FILE, "w") as handle:
            json.dump(status_json, handle, indent=2)
    print(f"Status weggeschreven naar {STATUS_FILE}: soc={status_json['soc']} charging={status_json['charging']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
