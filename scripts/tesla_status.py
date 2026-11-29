import json
import os
import sys
from datetime import datetime, timezone

from tesla_token import FLEET_BASE, acquire, json_request
from thuis_check import is_thuis
import thuis_check

STATUS_FILE = "tesla-status.json"
MIJL_NAAR_KM = 1.609344
VEHICLE_DATA_URL = "{FLEET_BASE}/api/1/vehicles/{vin}/vehicle_data"
ENDPOINTS_QUERY = "endpoints=charge_state,climate_state,drive_state,location_data,vehicle_state"


def build_status(data, display_name, vin):
    charge = (data.get("charge_state") or {})
    drive = (data.get("drive_state") or {})
    charging_state = charge.get("charging_state") or "Disconnected"
    speed_mph = drive.get("speed")
    speed_kmh = round(speed_mph * MIJL_NAAR_KM, 1) if speed_mph else 0.0
    driving = bool(speed_mph)
    range_miles = (
        charge.get("est_battery_range")
        or charge.get("battery_range")
        or charge.get("ideal_battery_range")
    )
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
        "driving": driving,
        "parked": not driving,
        "speedKmh": speed_kmh,
        "chargeLimit": charge.get("charge_limit_soc"),
        "thuis": thuis,
        "cable": charge.get("conn_charge_cable") or "",
        "geplandAan": bool(charge.get("scheduled_charging_pending")),
        "geplandStart": charge.get("scheduled_charging_start_time"),
        "asleep": False,
        "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def asleep_status(display_name, vin):
    return {
        "vehicle": display_name or "Tesla",
        "vin": vin,
        "soc": None,
        "rangeKm": None,
        "charging": False,
        "plugged": None,
        "powerKw": 0.0,
        "driving": False,
        "parked": None,
        "speedKmh": 0.0,
        "chargeLimit": None,
        "thuis": None,
        "asleep": True,
        "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def main():
    session = acquire()
    if not session:
        return 0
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
    status, data = json_request(f"{vehicle_data_url}?{ENDPOINTS_QUERY}", headers=headers)
    if status not in (200, 408, 423):
        print(f"vehicle_data met location_data mislukt (status {status}); nieuwe poging zonder endpoints")
        status, data = json_request(vehicle_data_url, headers=headers)
    response = data.get("response") or {}
    if status == 200 and "location_data" not in response:
        print(
            "location_data ontbreekt in de response; "
            f"aanwezige blokken: {sorted(response.keys())}"
        )
    if status in (408, 423) or (
        status == 200 and not data.get("response")
    ):
        print("Voertuig slaapt; geen actuele data opgevraagd")
        status_json = asleep_status(session["display_name"], vin)
    elif status != 200:
        print(f"Voertuigdata ophalen mislukt: status {status}: {json.dumps(data)[:300]}")
        return 1
    else:
        status_json = build_status(data["response"], session["display_name"], vin)

    with open(STATUS_FILE, "w") as handle:
        json.dump(status_json, handle, indent=2)
    print(f"Status weggeschreven naar {STATUS_FILE}: soc={status_json['soc']} charging={status_json['charging']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
