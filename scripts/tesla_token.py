import base64
import json
import os
import sys
import urllib.error
import time
import urllib.request
from urllib.parse import urlencode

TOKEN_URL = "https://fleet-auth.prd.vn.cloud.tesla.com/oauth2/v3/token"
FLEET_BASE = "https://fleet-api.prd.eu.vn.cloud.tesla.com"
API_BASE = "https://api.github.com"
REPO = "gijs1976/Stroomprijzen"
SECRET_NAME = "TESLA_REFRESH_TOKEN"


def json_request(url, data=None, headers=None, method=None):
    """HTTP-request met JSON-body. Geeft (status, dict) terug; bij HTTP-fouten
    (e.code, body) en bij netwerkfouten (None, {}) zodat aanroepers met
    'status != 200' veilig kunnen weiterwerken zonder traceback."""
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
    except (urllib.error.URLError, TimeoutError, OSError) as fout:
        print(f"Netwerkfout bij {url[:80]}: {fout}")
        return None, {}


def rotate_refresh_secret(pat, new_refresh_token):
    status, pk = json_request(
        f"{API_BASE}/repos/{REPO}/actions/secrets/public-key",
        headers={"Authorization": f"Bearer {pat}", "Accept": "application/vnd.github+json"},
    )
    if status != 200 or "key" not in pk:
        print(f"Secret-roteren mislukt (public key ophalen): status {status}")
        return False
    import nacl.public
    import nacl.encoding

    sealed = nacl.public.SealedBox(nacl.public.PublicKey(pk["key"].encode(), nacl.encoding.Base64Encoder()))
    encrypted = sealed.encrypt(new_refresh_token.encode())
    status, _ = json_request(
        f"{API_BASE}/repos/{REPO}/actions/secrets/{SECRET_NAME}",
        data=json.dumps(
            {
                "encrypted_value": base64.b64encode(encrypted).decode(),
                "key_id": pk["key_id"],
            }
        ).encode(),
        headers={
            "Authorization": f"Bearer {pat}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
        },
        method="PUT",
    )
    if status not in (201, 204):
        print(f"Secret-roteren mislukt: status {status}")
        return False
    print(f"Secret {SECRET_NAME} bijgewerkt met het nieuwe refresh-token")
    return True


def acquire():
    client_id = os.environ.get("TESLA_CLIENT_ID")
    client_secret = os.environ.get("TESLA_CLIENT_SECRET")
    refresh_token = os.environ.get("TESLA_REFRESH_TOKEN")
    if not client_id or not client_secret or not refresh_token:
        print("Tesla-secrets ontbreken; overslaan")
        return None

    status, token = json_request(
        TOKEN_URL,
        urlencode(
            {
                "grant_type": "refresh_token",
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
            }
        ).encode(),
        {"Content-Type": "application/x-www-form-urlencoded"},
    )
    if status != 200 or "access_token" not in token:
        print(f"Token verversen mislukt: status {status}: {json.dumps(token)[:300]}")
        return None

    new_refresh = token.get("refresh_token")
    if new_refresh and new_refresh != refresh_token:
        pat = os.environ.get("TESLA_GH_PAT")
        if pat:
            if not rotate_refresh_secret(pat, new_refresh):
                print("Waarschuwing: Tesla heeft het refresh-token geroteerd en het kon niet worden opgeslagen")
        else:
            print(
                "Waarschuwing: Tesla heeft het refresh-token geroteerd; zet secret TESLA_GH_PAT "
                f"(classic PAT met repo-scope) zodat {SECRET_NAME} automatisch wordt bijgewerkt"
            )

    access_token = token["access_token"]
    vin = os.environ.get("TESLA_VIN", "")
    headers = {"Authorization": f"Bearer {access_token}"}
    status, vehicles = json_request(
        f"{FLEET_BASE}/api/1/vehicles", headers={**headers, "Content-Type": "application/json"}
    )
    display_name = None
    chosen_id = ""
    if status == 200 and vehicles.get("response"):
        items = vehicles["response"]
        chosen = items[0]
        if vin:
            for item in items:
                if item.get("vin") == vin:
                    chosen = item
                    break
        vin = chosen.get("vin", vin)
        display_name = chosen.get("display_name")
        chosen_id = chosen.get("id", "")
    else:
        print(f"Voertuigen ophalen mislukt: status {status}: {json.dumps(vehicles)[:300]}")
    return {
        "access_token": access_token,
        "vin": vin,
        "display_name": display_name,
        "vehicle_id": chosen_id,
    }


def slim_token_overslaan():
    """SLIM_TOKEN_SKIP=1: bij slim-laden uit voor Tesla hoeft het token niet ververst."""
    if os.environ.get("SLIM_TOKEN_SKIP") != "1":
        return False
    try:
        with open("slim-state.json", encoding="utf-8") as handle:
            aufgeladen = json.load(handle)
    except (OSError, ValueError):
        aufgeladen = None
    slim = (opgeladen or {}).get("slim") or {}
    return isinstance(opgeladen, dict) and isinstance(slim, dict) and slim.get("tesla") is False


def check():
    """Exit 0 als er een geldige (niet-verlopen) access-token in de cache staat,
    anders 42. Bij SLIM_TOKEN_SKIP en slim.tesla=uit -> 0 (niets nodig)."""
    if slim_token_overslaan():
        print("Slim laden staat uit voor Tesla; token check overgeslagen")
        return 0
    try:
        with open("tesla-token.txt") as handle:
            token = handle.read().strip()
        with open("tesla-token-expiry.txt") as handle:
            expiry = float(handle.read().strip())
    except (OSError, ValueError):
        print("Geen token in cache")
        return 42
    if not token or expiry < time.time() + 300:
        print("Token verlopen of bijna verlopen")
        return 42
    print("Token OK uit cache")
    return 0


def main():
    if os.environ.get("SLIM_TOKEN_SKIP") == "1":
        opgeslagen = None
        try:
            with open("slim-state.json", encoding="utf-8") as handle:
                opgesladen = json.load(handle)
        except (OSError, ValueError):
            opgesladen = None
        slim = (opgesladen or {}).get("slim") or {}
        if isinstance(opgesladen, dict) and isinstance(slim, dict) and slim.get("tesla") is False:
            print("Slim laden staat uit voor Tesla; token niet ververst")
            return 0
    session = acquire()
    if not session:
        print("Geen Tesla-sessie beschikbaar; token niet ververst")
        return 1
    with open("tesla-token.txt", "w") as handle:
        handle.write(session["access_token"])
    # access-token is ~8h geldig; noteer vervaltijd zodat consumers kunnen checken
    with open("tesla-token-expiry.txt", "w") as handle:
        handle.write(str(time.time() + 7 * 3600))
    with open("tesla-vin.txt", "w") as handle:
        handle.write(session["vin"])
    if session["display_name"]:
        with open("tesla-name.txt", "w") as handle:
            handle.write(session["display_name"])
    with open("tesla-id.txt", "w") as handle:
        handle.write(str(session["vehicle_id"]))
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "check":
        sys.exit(check())
    sys.exit(main())
