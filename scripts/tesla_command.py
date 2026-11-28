import json
import os
import sys
import time
import urllib.error
import urllib.request

FLEET_BASE = "https://fleet-api.prd.eu.vn.cloud.tesla.com"
WAKE_WAIT = 20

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


def looks_asleep(status, result):
    if status in (408, 423, 504):
        return True
    response = result.get("response") or {}
    reason = str(response.get("reason", "")).lower()
    return status == 200 and response.get("result") is False and "unavailable" in reason


def main():
    token = read_file("tesla-token.txt")
    vehicle_id = read_file("tesla-id.txt")
    if not token or not vehicle_id:
        print("Geen token of vehicle-id; draai eerst scripts/tesla_token.py")
        return 1

    actie = os.environ.get("ACTIE", "")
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

    status, result = send_command(token, vehicle_id, endpoint, body)
    if looks_asleep(status, result):
        print("Auto slaapt; wordt gewekt en het commando wordt herhaald…")
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        json_request(
            f"{FLEET_BASE}/api/1/vehicles/{vehicle_id}/wake_up", b"{}", headers, method="POST"
        )
        time.sleep(WAKE_WAIT)
        status, result = send_command(token, vehicle_id, endpoint, body)

    response = result.get("response") or {}
    reason = str(response.get("reason", "")).lower()
    if "already" in reason:
        print(f"Commando {actie}: {reason}")
        return 0
    if status != 200 or not response.get("result"):
        print(f"Commando mislukt: status {status}: {json.dumps(result)[:300]}")
        return 1
    print(f"Commando {actie} uitgevoerd")
    return 0


if __name__ == "__main__":
    sys.exit(main())
