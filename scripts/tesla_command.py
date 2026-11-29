import json
import os
import sys
import time
import urllib.error
import urllib.request

FLEET_BASE = "https://fleet-api.prd.eu.vn.cloud.tesla.com"
WAKE_TIMEOUT = 120
WAKE_POLL = 10
VERIFY_INTERVAL = 15
WAKE_REASONS = ("could_not_wake_buses", "vehicle_unavailable", "vehicle_offline", "unavailable", "requested")

COMMANDS = {
    "charging-start": ("command/charge_start", None),
    "charging-stop": ("command/charge_stop", None),
    "set-charging-limit": ("command/set_charge_limit", "percent"),
}


def json_request(url, data=None, headers=None, method=None):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode()
            return resp.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}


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
        return 0
    print("Controleren of het laden daadwerkelijk start…")
    if wacht_tot_laden(token, vehicle_id, pogingen=5):
        print("Laden is gestart")
        return 0
    print("Laden start nog niet; commando opnieuw versturen…")
    uitkomst = verstuur_met_wake(token, vehicle_id, endpoint, body)
    if uitkomst is None:
        return 1
    if wacht_tot_laden(token, vehicle_id, pogingen=4):
        print("Laden is gestart")
        return 0
    print("Laden is na opnieuw versturen niet opgestart")
    return 1


if __name__ == "__main__":
    sys.exit(main())
