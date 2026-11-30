import json
import os
import sys
from datetime import datetime, timezone

from leapmotor_api import LeapmotorApiClient

from thuis_check import is_thuis
import thuis_check

STATUS_FILE = "leap-status.json"


def verzamel_status(client, vehicle=None):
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
    print(
        "Ruwe laadvelden: "
        f"acInputSlowCharge={getattr(battery, 'ac_input_slow_charge', None)} "
        f"dcInputFastCharge={getattr(battery, 'dc_input_fast_charge', None)} "
        f"chargeState={getattr(battery, 'charge_state', None)} "
        f"collectTime={getattr(status, 'collect_time', None)}"
    )
    raw = getattr(status, "raw", None)
    if isinstance(raw, dict):
        print("Ruwe status-payload: " + json.dumps(raw, sort_keys=True, default=str))
    model = getattr(vehicle, "car_type", None) or "Leapmotor"
    driving = getattr(status, "driving", None)
    speed = getattr(driving, "speed", None) if driving else None
    locatie = getattr(status, "location", None)
    thuis = is_thuis(
        getattr(locatie, "latitude", None),
        getattr(locatie, "longitude", None),
    )
    print(
        "Thuis-detectie: "
        f"thuis-punt ingesteld={thuis_check.thuis_punt() is not None} "
        f"locatie door auto={getattr(locatie, 'latitude', None) is not None} thuis={thuis}"
    )
    return {
        "vehicle": model,
        "soc": getattr(battery, "soc", None),
        "rangeKm": getattr(battery, "expected_mileage", None),
        "charging": bool(getattr(status, "is_charging", False)),
        "plugged": bool(getattr(status, "is_plugged", False)),
        "powerKw": getattr(battery, "charging_power_kw", None),
        "chargeLimit": (schedule or {}).get("chargesoc"),
        "driving": bool(getattr(status, "is_driving", False)),
        "parked": bool(getattr(status, "is_parked", False)),
        "speedKmh": speed,
        "thuis": thuis,
        "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def schrijf_status(payload, bestand=STATUS_FILE):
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
