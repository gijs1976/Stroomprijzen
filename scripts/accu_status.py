#!/usr/bin/env python3
"""Lees de SoC van de Balans Energie thuisaccu via het klantdashboard (onofficieel)
en schrijf accu-status.json weg.

Login: Django CSRF-login op https://dashboard.balansenergie.nl/accounts/login/,
daarna GET /customer/ (installatie-id) en /customer/current-history/api/ (reeks
met per punt veld "s" = SoC). Rate-limit: maximaal 1x per minuut (HTTP 429).
"""

import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

BE_BASE = "https://dashboard.balansenergie.nl"
LOGIN_PATH = "/accounts/login/"
CSRF_RE = re.compile(
    r'name=["\']csrfmiddlewaretoken["\']\s+value=["\']([^"\']+)'
    r'|value=["\']([^"\']+)\s+name=["\']csrfmiddlewaretoken["\']'
)
KLANT_RE = re.compile(r"/customer/([A-Za-z0-9_-]+)/(?:results|account)(?:/|[\"'?])")
ONGELDIG = re.compile(r"^(?:account|results|current-history|current-prices|undefined|null)$", re.I)
STATUS_FILE = "accu-status.json"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _opener(cookiejar, redirects=True):
    handlers = [urllib.request.HTTPCookieProcessor(cookiejar)]
    if not redirects:
        handlers.append(_NoRedirect())
    return urllib.request.build_opener(*handlers)


def _req(opener, url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    return opener.open(req, timeout=30)


def login(cookiejar, email, password):
    """Django CSRF-login; succes = redirect weg van de loginpagina."""
    nologin = _opener(cookiejar, redirects=False)
    with _req(nologin, BE_BASE + LOGIN_PATH) as r:
        html = r.read().decode()
    m = CSRF_RE.search(html)
    if not m:
        raise RuntimeError("Inlogpagina zonder CSRF-token; dashboard login is gewijzigd")
    token = m.group(1) or m.group(2)
    body = urllib.parse.urlencode(
        {"csrfmiddlewaretoken": token, "username": email, "password": password}
    ).encode()
    headers = {"Referer": BE_BASE + LOGIN_PATH, "Origin": BE_BASE}
    try:
        _req(nologin, BE_BASE + LOGIN_PATH, data=body, headers=headers)
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303) and LOGIN_PATH not in (e.headers.get("Location") or ""):
            return  # ingelogd
        raise RuntimeError(f"Inloggen mislukt (HTTP {e.code})")
    # 200 = loginpagina opnieuw gezeigt -> afgekeurd
    raise RuntimeError("Inloggen afgekeurd: controleer BALANS_EMAIL/BALANS_PASSWORD (exacte waarden, geen spaties)")


def vind_installatie(opener):
    with _req(opener, BE_BASE + "/customer/") as r:
        html = r.read().decode()
        pad = urllib.parse.urlparse(r.url).path
    m = re.match(r"^/customer/([^/]+)(?:/|$)", pad)
    if m and not ONGELDIG.match(m.group(1)):
        return m.group(1)
    for kandidaat in KLANT_RE.findall(html):
        if not ONGELDIG.match(kandidaat):
            return kandidaat
    raise RuntimeError("Geen installatie gevonden op het dashboard")


def _vind_punten(data):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("rows", "points", "history", "data", "results", "prices"):
            waarde = data.get(key)
            if isinstance(waarde, list):
                return waarde
        # "latest" is een enkel live-punt
        latest = data.get("latest")
        if isinstance(latest, dict):
            return [latest]
    return []


def haal_soc(opener, installatie):
    nu_ms = int(time.time() * 1000)
    params = urllib.parse.urlencode(
        {"installation": installatie, "start": nu_ms - 3600_000, "end": nu_ms + 60_000}
    )
    with _req(
        opener,
        f"{BE_BASE}/customer/current-history/api/?{params}",
        headers={"Accept": "application/json"},
    ) as r:
        raw = r.read().decode()
    data = json.loads(raw)
    if os.environ.get("ACCU_DEBUG") == "1":
        print(f"RAW current-history ({len(raw)} bytes): {raw[:4000]}")
    punten = [
        p
        for p in _vind_punten(data)
        if isinstance(p, dict)
        and isinstance(p.get("t"), (int, float))
        and isinstance(p.get("s"), (int, float))
        and 0 <= p["s"] <= 100
    ]
    if not punten:
        raise RuntimeError("Geen SoC-punten in history-response")
    laatste = max(punten, key=lambda p: p["t"])
    soc = round(float(laatste["s"]), 1)
    ts = int(laatste["t"])
    power_w = latest.get("bo") if (latest := laatste).get("bo") is not None else None
    if isinstance(power_w, (int, float)):
        power_w = round(float(power_w), 1)
    return soc, ts, power_w


HISTORY_FILE = "accu-history.json"
HISTORY_RETENTIE_MS = 2 * 24 * 3600 * 1000  # gisteren + vandaag = genoeg voor de grafiek


def _haal_historie_venster(opener, installatie, start, end):
    params = urllib.parse.urlencode({"installation": installatie, "start": start, "end": end})
    with _req(
        opener,
        f"{BE_BASE}/customer/current-history/api/?{params}",
        headers={"Accept": "application/json"},
    ) as r:
        data = json.loads(r.read().decode())
    return [
        [int(p["t"]), round(float(p["s"]), 1)]
        for p in _vind_punten(data)
        if isinstance(p, dict)
        and isinstance(p.get("t"), (int, float))
        and isinstance(p.get("s"), (int, float))
        and 0 <= p["s"] <= 100
    ]


def haal_soc_historie(opener, installatie, nu_ms):
    """SOC-historie over gisteren+vandaag (48h). Strategie: steeds zo groot mogelijk venster,
    met pauzes tussen calls (de API rate-limit op 429 bij burst). 48h in 1 call wordt
    geweigerd (400) -> probeer 24h-vensters (2 calls) -> fallback 6u-chunks (8 calls)."""
    start = nu_ms - HISTORY_RETENTIE_MS
    end = nu_ms + 60_000
    for venster_ms, pauze in ((HISTORY_RETENTIE_MS, 3), (24 * 3600 * 1000, 3), (6 * 3600 * 1000, 2)):
        punten = []
        ok = True
        chunk_start = start
        while chunk_start < end:
            chunk_end = min(chunk_start + venster_ms, end)
            try:
                punten.extend(_haal_historie_venster(opener, installatie, chunk_start, chunk_end))
            except urllib.error.HTTPError as fout:
                if fout.code == 400 and venster_ms > 6 * 3600 * 1000:
                    ok = False  # venster te groot -> kleinere vensters proberen
                    break
                if fout.code == 429:
                    print(f"SOC-historie chunk {chunk_start}: 429 rate-limit, retry na 10s")
                    time.sleep(10)
                    try:
                        punten.extend(_haal_historie_venster(opener, installatie, chunk_start, chunk_end))
                    except Exception as fout2:
                        print(f"SOC-historie chunk {chunk_start} definitief mislukt: {fout2}")
                else:
                    print(f"SOC-historie chunk {chunk_start} mislukt: {fout}")
            chunk_start = chunk_end
            if chunk_start < end:
                time.sleep(pauze)
        if ok and punten:
            return punten
        print(f"Venster {venster_ms // 3600000}u gaf geen resultaat; probeer kleinere vensters")
    return []


def sla_historie_op(opener, installatie, nu_ms):
    """Merge de opgehaalde historie in accu-history.json (dedupe op t, retentie 4 dagen)."""
    try:
        punten = haal_soc_historie(opener, installatie, nu_ms)
    except Exception as fout:
        print(f"SOC-historie ophalen mislukt (status wel ok): {fout}")
        punten = []
    try:
        with open(HISTORY_FILE, encoding="utf-8") as handle:
            bestaand = json.load(handle)
        if not isinstance(bestaand, list):
            bestaand = []
    except (OSError, ValueError):
        bestaand = []
    samen = {int(p[0]): p[1] for p in bestaand if isinstance(p, list) and len(p) == 2}
    for t, soc in punten:
        samen[t] = soc
    cutoff = nu_ms - HISTORY_RETENTIE_MS
    # downsample naar 1 punt per uur (gemiddelde SOC per uur) — zat voor de grafiek
    buckets = {}
    for t, soc in samen.items():
        if t < cutoff:
            continue
        b = t // 3600_000
        buckets.setdefault(b, []).append(soc)
    history = sorted([b * 3600_000, round(sum(v) / len(v), 1)] for b, v in buckets.items())
    # altijd schrijven (ook leeg/ongewijzigd) zodat de workflow het bestand kan add'en
    with open(HISTORY_FILE, "w", encoding="utf-8") as handle:
        json.dump(history, handle)
    print(f"SOC-historie opgeslagen: {len(history)} uur-punten")


def main():
    email = os.environ.get("BALANS_EMAIL")
    password = os.environ.get("BALANS_PASSWORD")
    if not email or not password:
        print("BALANS_EMAIL of BALANS_PASSWORD niet ingesteld; overslaan")
        return 0

    cookiejar = http.cookiejar.CookieJar()
    login(cookiejar, email, password)
    opener = _opener(cookiejar)
    installatie = vind_installatie(opener)
    try:
        soc, ts, power_w = haal_soc(opener, installatie)
    except Exception:
        # sessie verlopen? één keer opnieuw inloggen en retry
        login(cookiejar, email, password)
        opener = _opener(cookiejar)
        installatie = vind_installatie(opener)
        soc, ts, power_w = haal_soc(opener, installatie)

    payload = {
        "bron": "balansenergie",
        "installatie": installatie,
        "soc": soc,
        "powerW": power_w,
        "gemetenOp": datetime.fromtimestamp(ts / 1000, tz=timezone.utc).isoformat(timespec="seconds"),
        "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    with open(STATUS_FILE, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    print(f"Accu-status opgeslagen: SOC {soc}% (installatie {installatie})")
    if os.environ.get("ACCU_HISTORY", "true") != "false":
        sla_historie_op(opener, installatie, int(time.time() * 1000))
    else:
        print("ACCU_HISTORY=false: SOC-historie overgeslagen (alleen actuele status)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
