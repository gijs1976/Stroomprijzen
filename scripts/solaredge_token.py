"""Haalt een SolarEdge V2 access token op via het refresh token (Site Access OAuth2)
en slaat hem op in solaredge-token.txt voor hergebruik binnen dezelfde job.

Bij rotatie van het refresh token wordt het nieuwe token automatisch teruggezet
in het GitHub-secret SOLAREDGE_REFRESH_TOKEN (via SOLAREDGE_GH_PAT, classic PAT
met repo-scope) - zelfde patroon als TESLA_REFRESH_TOKEN/TESLA_GH_PAT.

Omgeving: SOLAREDGE_CLIENT_ID, SOLAREDGE_CLIENT_SECRET, SOLAREDGE_REFRESH_TOKEN,
SOLAREDGE_GH_PAT (optioneel). Zonder secrets: stil exit 0 ("overslaan").
"""

import base64
import json
import os
import sys
import urllib.parse

from tesla_token import json_request

TOKEN_URL = "https://monitoringapi.solaredge.com/v2/oauth2/token"
API_BASE = "https://api.github.com"
REPO = "gijs1976/Stroomprijzen"
SECRET_NAME = "SOLAREDGE_REFRESH_TOKEN"
TOKEN_FILE = "solaredge-token.txt"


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
    client_id = os.environ.get("SOLAREDGE_CLIENT_ID")
    client_secret = os.environ.get("SOLAREDGE_CLIENT_SECRET")
    refresh_token = os.environ.get("SOLAREDGE_REFRESH_TOKEN")
    if not client_id or not client_secret or not refresh_token:
        print("SolarEdge-secrets ontbreken; overslaan")
        return None

    status, token = json_request(
        TOKEN_URL,
        urllib.parse.urlencode(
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
        pat = os.environ.get("SOLAREDGE_GH_PAT")
        if pat:
            if not rotate_refresh_secret(pat, new_refresh):
                print("Waarschuwing: SolarEdge heeft het refresh-token geroteerd en het kon niet worden opgeslagen")
        else:
            print(
                "Waarschuwing: SolarEdge heeft het refresh-token geroteerd; zet secret SOLAREDGE_GH_PAT "
                f"(classic PAT met repo-scope) zodat {SECRET_NAME} automatisch wordt bijgewerkt. "
                "Let op: een refresh token verloopt na 14 dagen ongebruik."
            )
    return token["access_token"]


def main():
    access_token = acquire()
    if not access_token:
        return 0
    with open(TOKEN_FILE, "w") as handle:
        handle.write(access_token)
    return 0


if __name__ == "__main__":
    sys.exit(main())
