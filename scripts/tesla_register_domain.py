import base64
import json
import os
import sys
import urllib.error
import urllib.request
from urllib.parse import urlencode

BASE_URL = "https://fleet-api.prd.eu.vn.cloud.tesla.com"
TOKEN_URL = "https://auth.tesla.com/oauth2/v3/token"
DOMAIN = "gijs1976.github.io"


EXPECTED_PUBLIC_KEY = (
    "045b0958dff840ac47c4f2f80de5160fcb813cc4b5262e0aee8512fe9d0b"
    "907a6a5423f7c9be4b2b399a291f5bd993e353bb41735855c2d69c6f341a4cf3fe551d"
)


def normalize_public_key(key):
    key = key.strip()
    if key.startswith("MFkw"):
        der = base64.b64decode(key)
        return der[-65:].hex()
    return key.lower().replace(" ", "")


def json_request(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode()
            return resp.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}


def main():
    client_id = os.environ.get("TESLA_CLIENT_ID")
    client_secret = os.environ.get("TESLA_CLIENT_SECRET")
    if not client_id or not client_secret:
        print("TESLA_CLIENT_ID of TESLA_CLIENT_SECRET ontbreekt in secrets")
        return 1

    status, token = json_request(
        TOKEN_URL,
        data=urlencode(
            {
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
                "audience": BASE_URL,
                "scope": "openid vehicle_device_data vehicle_cmds vehicle_charging_cmds",
            }
        ).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    if status != 200 or "access_token" not in token:
        print(f"Partner-token ophalen mislukt: status {status}: {json.dumps(token)[:500]}")
        return 1
    print("Partner-token opgehaald")

    headers = {
        "Authorization": f"Bearer {token['access_token']}",
        "Content-Type": "application/json",
    }

    status, result = json_request(
        f"{BASE_URL}/api/1/partner_accounts",
        data=json.dumps({"domain": DOMAIN}).encode(),
        headers=headers,
    )
    if status != 200:
        print(f"Domeinregistratie mislukt: status {status}: {json.dumps(result)[:500]}")
        if status not in (409,):
            return 1
        print("Domein lijkt al geregistreerd, ga verder met controle")
    else:
        print(f"Domein geregistreerd: {json.dumps(result)[:500]}")

    status, pubkey = json_request(
        f"{BASE_URL}/api/1/partner_accounts/public_key?{urlencode({'domain': DOMAIN})}",
        headers=headers,
    )
    if status != 200:
        print(f"Public key-controle mislukt: status {status}: {json.dumps(pubkey)[:500]}")
        return 1
    key = normalize_public_key(pubkey.get("response", {}).get("public_key", ""))
    print(f"Public key-controle: status {status}")
    print(f"Geregistreerde key begint met: {key[:60]}")
    if key != EXPECTED_PUBLIC_KEY:
        print("Waarschuwing: geregistreerde key komt niet overeen met verwachte key")
        return 1
    print("Domeinregistratie voltooid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
