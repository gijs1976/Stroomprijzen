import base64
import hashlib
import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.request
from urllib.parse import parse_qs, quote, urlencode, urlparse

AUTH_URL = "https://fleet-auth.prd.vn.cloud.tesla.com/oauth2/v3/authorize"
TOKEN_URL = "https://fleet-auth.prd.vn.cloud.tesla.com/oauth2/v3/token"
REDIRECT_URI = "https://gijs1976.github.io/Stroomprijzen/"
SCOPES = "openid offline_access vehicle_device_data vehicle_cmds vehicle_charging_cmds vehicle_location"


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
    client_id = os.environ.get("TESLA_CLIENT_ID", "")
    client_secret = os.environ.get("TESLA_CLIENT_SECRET", "")
    if not client_id or not client_secret:
        print("Exporteer eerst TESLA_CLIENT_ID en TESLA_CLIENT_SECRET en voer dit script opnieuw uit")
        return 1
    if not re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", client_id.strip()):
        print(
            "TESLA_CLIENT_ID ziet er niet uit als een UUID. Kopieer de echte waarde "
            "uit developer.tesla.com (bijvoorbeeld: 1234abcd-12ab-34cd-56ef-1234567890ab)"
        )
        return 1

    client_id = client_id.strip()
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    state = secrets.token_urlsafe(24)

    parameters = {
        "client_id": quote(client_id, safe=""),
        "redirect_uri": quote(REDIRECT_URI, safe=":/"),
        "response_type": "code",
        "scope": quote(SCOPES, safe=""),
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": quote(state, safe=""),
        "prompt": "login",
        "prompt_missing_scopes": "true",
    }
    authorize = AUTH_URL + "?" + "&".join(f"{k}={v}" for k, v in parameters.items())
    print("Open deze URL in de browser en log in met je Tesla-account:")
    print()
    print(authorize)
    print()
    callback = input(
        "Je landt daarna op de Stroomprijzen-pagina; plak hier de volledige URL uit de adresbalk: "
    ).strip()

    if callback.startswith("http"):
        query = parse_qs(urlparse(callback).query)
        code = (query.get("code") or [""])[0]
        if (query.get("state") or [""])[0] != state:
            print("state komt niet overeen; afgebroken")
            return 1
    else:
        code = callback
    if not code:
        print("Geen code gevonden in de opgegeven URL")
        return 1

    status, token = json_request(
        TOKEN_URL,
        urlencode(
            {
                "grant_type": "authorization_code",
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "redirect_uri": REDIRECT_URI,
                "code_verifier": verifier,
            }
        ).encode(),
        {"Content-Type": "application/x-www-form-urlencoded"},
    )
    if status != 200 or "access_token" not in token:
        print(f"Code-uitwisseling mislukt: status {status}: {json.dumps(token)[:500]}")
        return 1

    print()
    print("Gelukt! Zet het refresh-token hieronder als GitHub-secret TESLA_REFRESH_TOKEN")
    print("(Stroomprijzen > Settings > Secrets and variables > Actions):")
    print()
    print(token["refresh_token"])
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
