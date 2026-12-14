"""Eenmalige OAuth-consent voor SolarEdge API V2 (Site Access).

Stappen:
1. Maak op developer.solaredge.com een developer-account (Free tier is genoeg)
   en registreer een "Site Access"-app. Noteer Client ID en Client Secret
   (het secret is maar 1x zichtbaar) en stel de redirect URI in op
   http://localhost:8080/oauth/callback (of een eigen keuze).
2. Voer lokaal uit:
     SOLAREDGE_CLIENT_ID=... SOLAREDGE_CLIENT_SECRET=... python scripts/solaredge_oauth.py
3. Open de geprinte URL, log in met je mySolarEdge-account en autoriseer de
   site met scopes SITE_DATA DEVICE_DATA. Plak daarna de volledige callback-URL.
4. Het refresh-token printen -> zet dit als GitHub-secret SOLAREDGE_REFRESH_TOKEN
   (Settings > Secrets and variables > Actions). Zet ook SOLAREDGE_CLIENT_ID,
   SOLAREDGE_CLIENT_SECRET, SOLAREDGE_SITE_ID en SOLAREDGE_GH_PAT (classic PAT
   met repo-scope, voor automatische rotatie van het refresh-token).

API V1 is sinds 2026-11-03 gepensioneerd (HTTP 410); alleen V2 werkt nog.
"""

import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.request
from urllib.parse import parse_qs, quote, urlencode, urlparse

AUTH_URL = "https://connect.solaredge.com/authorize"
TOKEN_URL = "https://monitoringapi.solaredge.com/v2/oauth2/token"
DEFAULT_REDIRECT_URI = "http://localhost:8080/oauth/callback"
SCOPES = "SITE_DATA DEVICE_DATA"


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
    except (urllib.error.URLError, TimeoutError, OSError) as fout:
        print(f"Netwerkfout bij {url[:80]}: {fout}")
        return None, {}


def main():
    client_id = (os.environ.get("SOLAREDGE_CLIENT_ID") or "").strip()
    client_secret = (os.environ.get("SOLAREDGE_CLIENT_SECRET") or "").strip()
    if not client_id or not client_secret:
        print("Exporteer eerst SOLAREDGE_CLIENT_ID en SOLAREDGE_CLIENT_SECRET en voer dit script opnieuw uit")
        return 1
    redirect_uri = (os.environ.get("SOLAREDGE_REDIRECT_URI") or DEFAULT_REDIRECT_URI).strip()

    state = secrets.token_urlsafe(24)
    parameters = {
        "response_type": "code",
        "client_id": quote(client_id, safe=""),
        "redirect_uri": quote(redirect_uri, safe=":/"),
        "scope": quote(SCOPES, safe=""),
        "state": quote(state, safe=""),
    }
    authorize = AUTH_URL + "?" + "&".join(f"{k}={v}" for k, v in parameters.items())
    print("Open deze URL in de browser en log in met je mySolarEdge-account:")
    print()
    print(authorize)
    print()
    print(f"Redirect URI die je bij de app geregistreerd moet hebben: {redirect_uri}")
    print("Scopes: SITE_DATA DEVICE_DATA")
    print()
    callback = input("Plak hier de volledige callback-URL uit de adresbalk (of alleen de code): ").strip()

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
                "redirect_uri": redirect_uri,
            }
        ).encode(),
        {"Content-Type": "application/x-www-form-urlencoded"},
    )
    if status != 200 or "refresh_token" not in token:
        print(f"Code-uitwisseling mislukt: status {status}: {json.dumps(token)[:500]}")
        return 1

    print()
    print("Gelukt! Zet het refresh-token hieronder als GitHub-secret SOLAREDGE_REFRESH_TOKEN")
    print("(Stroomprijzen > Settings > Secrets and variables > Actions):")
    print()
    print(token["refresh_token"])
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
