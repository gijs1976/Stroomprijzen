"""Lees de SolarEdge V2 site-overview (huidig vermogen, energie vandaag, lifetime)
en schrijf solaredge-status.json weg.

Authenticatie: Site Access OAuth2. De token-stap van deze job writes
solaredge-token.txt; die wordt hier hergebruikt zodat het refresh-token niet
twee keer per run wordt verbruikt/geroteerd.

V2-endpoint: GET https://monitoringapi.solaredge.com/v2/sites/{siteId}/overview
met header Authorization: Bearer <access_token>. Bij 401: 1x verversen en retry.

Omgeving: SOLAREDGE_SITE_ID (+ SOLAREDGE_CLIENT_ID/SECRET/REFRESH_TOKEN voor
de fallback-refresh). Zonder secrets: stil exit 0.
"""

import json
import os
import sys
from datetime import datetime, timezone

from tesla_token import json_request
from solaredge_token import acquire

API_BASE = "https://monitoringapi.solaredge.com/v2"
STATUS_FILE = "solaredge-status.json"
HISTORY_FILE = "solaredge-history.json"
TOKEN_FILE = "solaredge-token.txt"
SITE_TZ = "Europe/Amsterdam"


def sessie_uit_bestand():
    try:
        with open(TOKEN_FILE) as handle:
            token = handle.read().strip()
        return token or None
    except OSError:
        return None


def _get(pad, *sleutels):
    for sleutel in sleutels:
        if isinstance(pad, dict) and sleutel in pad:
            pad = pad[sleutel]
        else:
            return None
    return pad


def _num(waarde):
    # V2 verpakt waarden soms als {"value": ..., "unit": "WH"}; dat parsen we ook.
    if isinstance(waarde, dict):
        waarde = waarde.get("value")
    if isinstance(waarde, (int, float)) and not isinstance(waarde, bool):
        return float(waarde)
    return None


def parse_overview(data):
    """Best-effort parse van de V2 overview. V2 kan de velden op root-niveau
    óf onder "overview" zetten; probeer beide."""
    roots = []
    if isinstance(data, dict):
        roots.append(data)
        if isinstance(data.get("overview"), dict):
            roots.append(data["overview"])

    def _eerste(*paden):
        for root in roots:
            for pad in paden:
                waarde = _get(root, *pad)
                if waarde is not None:
                    return waarde
        return None

    power = _eerste(("currentPower", "power"), ("currentPower",), ("power",), ("siteCurrentPower",))
    # V2 overview (live shape): {"siteId": ..., "production": {"total": <Wh>, "unit": "WH", ...},
    # "consumption": {...}} - default venster is vandaag. V1-achtige velden als fallback.
    vandaag = _eerste(
        ("production", "total"), ("lastDayData", "energy"), ("lastDayData", "production"),
        ("todayEnergy",), ("today", "energy"), ("production", "today"),
    )
    lifetime = _eerste(("lifeTimeData", "energy"), ("lifetimeEnergy",), ("lifetime", "energy"))
    return {
        "powerW": _num(power),
        "energyTodayWh": _num(vandaag),
        "lifetimeWh": _num(lifetime),
    }


def haal_overview(token, site_id):
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    return json_request(f"{API_BASE}/sites/{site_id}/overview", headers=headers)


def haal_power(token, site_id):
    """V2 overview bevat geen currentPower; GET /sites/{id}/power geeft een
    reeks met latest_value (unit W) - dat is het huidige vermogen."""
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    status, data = json_request(f"{API_BASE}/sites/{site_id}/power", headers=headers)
    if status != 200 or not isinstance(data, dict):
        print(f"/power ophalen: status {status}; raw: {json.dumps(data)[:300]}")
        return None
    for pad in (
        ("power", "latest_value"), ("power", "latestValue"), ("latest_value",), ("latestValue",),
        ("power", "value"), ("power", "power"), ("power",), ("siteCurrentPower",),
    ):
        waarde = _get(data, *pad)
        if waarde is not None:
            return _num(waarde)
    print(f"/power: geen waarde gevonden; keys: {sorted(data.keys())}; raw: {json.dumps(data)[:300]}")
    return None


def haal_credits(token):
    """Account credit balance (Basic Monitoring API 'Get account credit balance').
    Probeert een paar kandidaat-paden; eerste 200 wint. Non-fatal: bij 404/403 -> None."""
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    for pad in ("/accounts/credits", "/accounts/credit-balance", "/account/credits",
                "/accounts/creditBalance", "/credits"):
        status, data = json_request(f"{API_BASE}{pad}", headers=headers)
        print(f"credits probe {pad}: status {status}" + (f" raw: {json.dumps(data)[:300]}" if status != 200 else ""))
        if status == 200:
            return data
    return None


def _iso_utc(dt):
    """tz-aware datetime -> UTC ISO-8601 met Z (V2 accepteert geen naive timestamps)."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def haal_energy_details(token, site_id, start, end):
    """V2 site-energie per bucket: GET /v2/sites/{id}/energy?from&to&resolution=HOUR&unit=WH
    (V2 hernoemde energyDetails -> /energy, timeUnit -> resolution, startTime/endTime -> from/to).
    start/end tz-aware; wordt als UTC-instant verstuurd.
    Response: {"energy": {"resolution": "HOUR", "unit": "WH",
                           "values": [{"date": "...", "value": <Wh>}, ...]}}
    """
    from urllib.parse import urlencode
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    params = urlencode({
        "from": _iso_utc(start),
        "to": _iso_utc(end),
        "resolution": "HOUR",
        "unit": "WH",
    })
    return json_request(f"{API_BASE}/sites/{site_id}/energy?{params}", headers=headers)


def _parse_energy_values(data):
    """Best-effort: V2 /energy -> data['energy']['values']; val fallback paden."""
    if not isinstance(data, dict):
        return None
    for pad in (("energy", "values"), ("values",), ("energyDetails", "values"),
                ("energyDetails", "meters", 0, "values")):
        waarde = data
        ok = True
        for sleutel in pad:
            if isinstance(waarde, dict) and sleutel in waarde:
                waarde = waarde[sleutel]
            elif isinstance(waarde, list) and isinstance(sleutel, int) and len(waarde) > sleutel:
                waarde = waarde[sleutel]
            else:
                ok = False
                break
        if ok and isinstance(waarde, list):
            return waarde
    return None


def _parse_energy_points(waarden, tz, bucket):
    """Parse V2 energy-waarden [{date/timestamp, value Wh}] -> bucket[t_ms] = kWh."""
    for v in waarden:
        try:
            raw_date = str(v.get("date") or v.get("timestamp") or v.get("time") or "")
            if "T" in raw_date:
                dt = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=tz)
            else:
                dt = datetime.strptime(raw_date, "%Y-%m-%d %H:%M:%S").replace(tzinfo=tz)
            wh = float(v.get("value") or 0)
        except (KeyError, ValueError, TypeError):
            continue
        bucket[int(dt.timestamp() * 1000)] = round(wh / 1000.0, 4)


def schrijf_history(token, site_id, uren=48):
    """Laatste `uren` uur productie (Wh per uur) -> solaredge-history.json
    als [[t_ms_utc, kWh], ...]. Alleen bij handmatige refresh (API-credits).

    V2-limiet: resolution=HOUR maximaal 24h per call -> chuncken in 24h-stukken.
    """
    import time as _time
    from datetime import timedelta
    from zoneinfo import ZoneInfo
    tz = ZoneInfo(SITE_TZ)
    now_local = datetime.now(tz).replace(minute=0, second=0, microsecond=0)
    end = now_local
    start = end - timedelta(hours=uren)
    bucket = {}
    cur = start
    while cur < end:
        nxt = min(cur + timedelta(hours=24), end)
        status, data = haal_energy_details(token, site_id, cur, nxt)
        if status == 401:
            print("/energy 401; token verversen en retry")
            token = acquire()
            if not token:
                return False
            status, data = haal_energy_details(token, site_id, cur, nxt)
        if status != 200 or not isinstance(data, dict):
            print(f"/energy [{cur} .. {nxt}] mislukt: status {status}: {json.dumps(data)[:300]}")
            return False
        waarden = _parse_energy_values(data)
        if not waarden:
            print(f"/energy [{cur} .. {nxt}]: geen waarden; keys={sorted(data.keys())}")
            return False
        _parse_energy_points(waarden, tz, bucket)
        print(f"/energy chunk {cur:%Y-%m-%d %H:%M}..{nxt:%H:%M}: {len(waarden)} buckets")
        cur = nxt
        _time.sleep(1)  # rate-limit vriendelijk
    punten = sorted([t, k] for t, k in bucket.items())
    payload = {
        "bron": "solaredge V2 /sites/{id}/energy resolution=HOUR (site productie)",
        "site": site_id,
        "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "uren": punten,  # [[t_ms_utc, kWh], ...]
    }
    with open(HISTORY_FILE, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=1)
        handle.write("\n")
    print(f"solaredge-history.json opgeslagen: {len(punten)} uur-punten "
          f"(totaal {round(sum(p[1] for p in punten), 1)} kWh in window)")
    return True


def main():
    site_id = (os.environ.get("SOLAREDGE_SITE_ID") or "").strip()
    if not site_id:
        print("SOLAREDGE_SITE_ID niet ingesteld; overslaan")
        return 0

    token = sessie_uit_bestand()
    if token:
        print("Access-token hergebruikt uit solaredge-token.txt; refresh-token niet verbruikt")
    else:
        token = acquire()
    if not token:
        return 0

    status, data = haal_overview(token, site_id)
    if status == 401:
        print("Access token verlopen (401); 1x verversen en opnieuw proberen")
        token = acquire()
        if not token:
            return 1
        status, data = haal_overview(token, site_id)
    if status != 200:
        print(f"Overview ophalen mislukt: status {status}: {json.dumps(data)[:300]}")
        return 1
    if isinstance(data, dict):
        print(f"Overview response keys: {sorted(data.keys())}; raw (eerste 600 tekens): {json.dumps(data)[:600]}")

    waarden = parse_overview(data if isinstance(data, dict) else {})
    if waarden["powerW"] is None:
        pw = haal_power(token, site_id)
        if pw is not None:
            waarden["powerW"] = pw
            print(f"Huidig vermogen via /power fallback: {pw} W")
    credits = None
    try:
        credits = haal_credits(token)
    except Exception as fout:  # noqa: BLE001
        print(f"Credits ophalen mislukt (non-fatal): {fout}")
    payload = {
        "bron": "solaredge",
        "site": site_id,
        **{k: v for k, v in waarden.items() if v is not None},
        "credits": credits,
        "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    with open(STATUS_FILE, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(
        f"SolarEdge-status opgeslagen: site {site_id} "
        f"powerW={payload.get('powerW')} vandaagWh={payload.get('energyTodayWh')}"
    )
    # Uurlijkse opbrengst afgelopen 48h (alleen bij handmatige refresh: credits)
    try:
        schrijf_history(token, site_id, uren=48)
    except Exception as fout:  # noqa: BLE001
        print(f"History wegschrijven mislukt (status blijft leidend): {fout}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
