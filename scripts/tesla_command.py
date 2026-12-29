import json
import os
import sys
import time

from tesla_status import asleep_status, build_status
from tesla_token import json_request

FLEET_BASE = "https://fleet-api.prd.eu.vn.cloud.tesla.com"
WAKE_TIMEOUT = 120
WAKE_POLL = 10
VERIFY_INTERVAL = 15
STATUS_FILE = "tesla-status.json"
BEVESTIG_TIMEOUT = 30
BEVESTIG_INTERVAL = 10
WAKE_REASONS = ("could_not_wake_buses", "vehicle_unavailable", "vehicle_offline", "unavailable", "requested")

COMMANDS = {
    "charging-start": ("command/charge_start", None),
    "charging-stop": ("command/charge_stop", None),
    "set-charging-limit": ("command/set_charge_limit", "percent"),
}


def read_file(name):
    try:
        with open(name) as handle:
            return handle.read().strip()
    except OSError:
        return ""


def send_command(token, vehicle_id, endpoint, body):
    url = f"{FLEET_BASE}/api/1/vehicles/{vehicle_id}/{endpoint}"
    data = json.dumps(body).encode() if body else b""
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    return json_request(url, data, headers, method="POST")


def needs_wake(status, result):
    if status in (408, 423, 504):
        return True
    response = result.get("response") or {}
    reason = str(response.get("reason", "")).lower()
    return status == 200 and response.get("result") is False and any(w in reason for w in WAKE_REASONS)


def haal_laadstaat(token, vehicle_id):
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    status, data = json_request(
        f"{FLEET_BASE}/api/1/vehicles/{vehicle_id}/vehicle_data", headers=headers
    )
    if status != 200:
        return None
    charge = (data.get("response") or {}).get("charge_state") or {}
    return str(charge.get("charging_state") or "")


def wacht_tot_laden(token, vehicle_id, pogingen):
    for poging in range(pogingen):
        time.sleep(VERIFY_INTERVAL)
        staat = haal_laadstaat(token, vehicle_id)
        print(f"  statuscheck {poging + 1}: {staat or 'onbekend'}")
        if staat in ("Charging", "Starting"):
            return True
    return False


def verstuur_met_wake(token, vehicle_id, endpoint, body):
    status, result = send_command(token, vehicle_id, endpoint, body)
    if needs_wake(status, result):
        print("Auto slaapt; wordt gewekt en gewacht tot hij online is…")
        if not wake_and_wait(token, vehicle_id):
            print("Auto kwam niet binnen 2 minuten online")
            return None
        status, result = send_command(token, vehicle_id, endpoint, body)
    return status, result


def wake_and_wait(token, vehicle_id):
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    json_request(
        f"{FLEET_BASE}/api/1/vehicles/{vehicle_id}/wake_up", b"{}", headers, method="POST"
    )
    deadline = time.time() + WAKE_TIMEOUT
    while time.time() < deadline:
        time.sleep(WAKE_POLL)
        status, data = json_request(f"{FLEET_BASE}/api/1/vehicles/{vehicle_id}", headers=headers)
        state = str((data.get("response") or {}).get("state", "")).lower()
        if state == "online":
            return True
    return False


def lees_voertuigdata(token, vehicle_id):
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    return json_request(
        f"{FLEET_BASE}/api/1/vehicles/{vehicle_id}/vehicle_data", headers=headers
    )


def bevestigingscontrole(actie, percentage):
    if actie == "set-charging-limit":
        waarde = int(percentage)

        def controle(payload):
            return payload.get("chargeLimit") == waarde

        return controle
    if actie == "charging-start":

        def controle(payload):
            return payload.get("charging") is True

        return controle
    if actie == "charging-stop":

        def controle(payload):
            return payload.get("charging") is False

        return controle
    return None


def schrijf_status_na_commando(token, vehicle_id, actie, percentage):
    try:
        with open(STATUS_FILE) as handle:
            vorige = json.load(handle)
    except (OSError, ValueError):
        vorige = {}
    display_name = vorige.get("vehicle") or "Tesla"
    vin = vorige.get("vin")
    controle = bevestigingscontrole(actie, percentage)
    deadline = time.time() + BEVESTIG_TIMEOUT
    status_json = None
    while True:
        status, data = lees_voertuigdata(token, vehicle_id)
        response = data.get("response") or {}
        if status in (408, 423) or (
            status == 200 and (not response or "charge_state" not in response)
        ):
            status_json = asleep_status(display_name, vin)
            break
        if status == 200:
            status_json = build_status(response, display_name, vin)
            if controle is None or controle(status_json):
                break
        if time.time() >= deadline:
            break
        time.sleep(BEVESTIG_INTERVAL)
    if status_json is None:
        print("Geen status kunnen lezen na het commando; de status-workflow doet dit later")
        return False
    bevestigd = controle is None or controle(status_json)
    if not bevestigd:
        print(f"Auto heeft de wijziging niet binnen {BEVESTIG_TIMEOUT} s NIET bevestigd; commando telt als mislukt")
    with open(STATUS_FILE, "w") as handle:
        json.dump(status_json, handle, indent=2)
    print(
        f"Status weggeschreven naar {STATUS_FILE}: "
        f"soc={status_json['soc']} charging={status_json['charging']}"
    )
    return bevestigd


def main():
    token = read_file("tesla-token.txt")
    vehicle_id = read_file("tesla-id.txt")
    if not token or not vehicle_id:
        print("Geen token of vehicle-id; draai eerst scripts/tesla_token.py")
        return 1

    actie = os.environ.get("ACTIE", "")
    if actie == "wake":
        print("Auto wordt gewekt…")
        if not wake_and_wait(token, vehicle_id):
            print("Auto kwam niet binnen 2 minuten online")
            return 1
        print("Auto is online")
        if not schrijf_status_na_commando(token, vehicle_id, "wake", ""):
            print("Auto is online, maar de actuele status kon niet worden gelezen")
            return 1
        return 0
    if actie not in COMMANDS:
        print(f"Onbekende actie: {actie}")
        return 1
    endpoint, body_field = COMMANDS[actie]
    body = None
    if body_field:
        percentage = os.environ.get("PERCENTAGE", "").strip()
        if not percentage:
            print("Percentage ontbreekt voor set-charging-limit")
            return 1
        body = {body_field: int(percentage)}

    uitkomst = verstuur_met_wake(token, vehicle_id, endpoint, body)
    if uitkomst is None:
        return 1
    status, result = uitkomst

    response = result.get("response") or {}
    reason = str(response.get("reason", "")).lower()
    if status != 200 or not (response.get("result") or "already" in reason or reason == "requested"):
        print(f"Commando mislukt: status {status}: {json.dumps(result)[:300]}")
        return 1
    print(f"Commando {actie}: {reason or 'uitgevoerd'}")

    if actie != "charging-start":
        bevestigd = schrijf_status_na_commando(token, vehicle_id, actie, os.environ.get("PERCENTAGE", "").strip())
        if actie in ("set-charging-limit", "charging-stop") and not bevestigd:
            return 1
        return 0
    print("Controleren of het laden daadwerkelijk start\u2026")
    gelukt = wacht_tot_laden(token, vehicle_id, pogingen=5)
    if not gelukt:
        print("Laden start nog niet; commando opnieuw versturen\u2026")
        uitkomst = verstuur_met_wake(token, vehicle_id, endpoint, body)
        if uitkomst is None:
            return 1
        gelukt = wacht_tot_laden(token, vehicle_id, pogingen=4)
    status_bevestigd = schrijf_status_na_commando(token, vehicle_id, actie, os.environ.get("PERCENTAGE", "").strip())
    if gelukt and status_bevestigd:
        print("Laden is gestart")
        return 0
    if not gelukt:
        print("Laden is na opnieuw versturen niet opgestart")
    else:
        print("Laden is gestart, maar de status kon niet worden bevestigd")
    return 1


if __name__ == "__main__":
    sys.exit(main())
