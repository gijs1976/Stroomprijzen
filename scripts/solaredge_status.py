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


def haal_energy_details(token, site_id, start, end):
    """GET /v2/sites/{id}/energyDetails?meters=PRODUCTION&timeUnit=HOUR.

    start/end als naive datetime in site-tijdzone ("yyyy-MM-dd HH:mm:ss").
    Geeft (status, data) terug; data['energyDetails']['meters'][0]['values']
    = [{"date": "yyyy-MM-dd HH:mm:ss", "value": <Wh>}, ...]
    """
    from urllib.parse import urlencode
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    params = urlencode({
        "meters": "PRODUCTION",
        "timeUnit": "HOUR",
        "startTime": start.strftime("%Y-%m-%d %H:%M:%S"),
        "endTime": end.strftime("%Y-%m-%d %H:%M:%S"),
    })
    return json_request(f"{API_BASE}/sites/{site_id}/energyDetails?{params}", headers=headers)


def schrijf_history(token, site_id, uren=48):
    """Laatste `uren` uur productie (Wh per uur) -> solaredge-history.json
    als [[t_ms_utc, kWh], ...]. Alleen bij handmatige refresh (API-credits)."""
    from datetime import timedelta
    from zoneinfo import ZoneInfo
    tz = ZoneInfo(SITE_TZ)
    now_local = datetime.now(tz).replace(minute=0, second=0, microsecond=0)
    end = now_local
    start = now_local - timedelta(hours=uren)
    status, data = haal_energy_details(token, site_id, start, end)
    if status == 401:
        print("energyDetails 401; token verversen en retry")
        return False
    if status != 200 or not isinstance(data, dict):
        print(f"energyDetails ophalen mislukt: status {status}: {json.dumps(data)[:300]}")
        return False
    meters = _get(data, "energyDetails", "meters") or []
    waarden = None
    for meter in meters:
        if isinstance(meter, dict) and str(meter.get("type", "")).upper() == "PRODUCTION":
            waarden = meter.get("values")
            break
    if waarden is None and meters and isinstance(meters[0], dict):
        waarden = meters[0].get("values")
    if not waarden:
        print("energyDetails: geen PRODUCTION-waarden gevonden")
        return False
    punten = []
    for v in waarden:
        try:
            dt = datetime.strptime(v["date"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=tz)
            wh = float(v.get("value") or 0)
        except (KeyError, ValueError, TypeError):
            continue
        punten.append([int(dt.timestamp() * 1000), round(wh / 1000.0, 4)])
    punten.sort(key=lambda p: p[0])
    payload = {
        "bron": "solaredge energyDetails HOUR (PRODUCTION)",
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
    payload = {
        "bron": "solaredge",
        "site": site_id,
        **{k: v for k, v in waarden.items() if v is not None},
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
