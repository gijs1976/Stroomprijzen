"""Verwachte zon-opbrengst ophalen via de PVGIS API (EU JRC) en publiceren
als solar-forecast.json.

Per dakzijde (oost/west) wordt een seriescalc-call gedaan (TMY, uurwaarden
met pvcalculation=1). Daaruit worden afgeleid:
- jaarKwh / maandKwh[12]: totale energie per jaar / maand
- uurProfiel[24]: gemiddelde kWh per uur-van-de-dag (voor de grafiek-lijn)

Alle waarden worden geschaald met CALIBRATIE ( geijkt op de werkelijke
jaaropbrengst van de installatie). Input via environment:
  HOME_LAT, HOME_LON     locatie (secrets)
  ZIJDEN                 bv. "oost:14x405:-110,west:16x405:70" (optioneel;
                         default = de standaard config van dit dak)
  DAKHOEK                dakhelling in graden (default 60)
  LOSS                   PVGIS systeemverlies % (default 14)
  CALIBRATIE             factor op PVGIS-waarden (default 0.93, geijkt op 8000 kWh/jr)
"""

import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

PVGIS = "https://re.jrc.ec.europa.eu/api/v5_3/seriescalc"
OUTPUT = "solar-forecast.json"
DEFAULT_ZIJDEN = "oost:14x405:-110,west:16x405:70"


def env_float(name, default):
    try:
        return float(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


def env_int(name, default):
    try:
        return int(float(os.environ.get(name, "").strip() or default))
    except ValueError:
        return default


def parse_zijden(raw):
    """'oost:14x405:-110,west:16x405:70' -> [{'naam','panelen','wp','aspect'}, ...]"""
    zijden = []
    for stuk in raw.split(","):
        stuk = stuk.strip()
        if not stuk:
            continue
        naam, rest = stuk.split(":", 1)
        panelen_s, aspect_s = rest.split(":")
        panelen, wp = panelen_s.split("x")
        zijden.append({
            "naam": naam.strip(),
            "panelen": int(panelen),
            "wp": int(wp),
            "aspect": int(float(aspect_s)),
        })
    return zijden


def pvgis_series(kwp, aspect, angle, loss, lat, lon, jaar, pogingen=2):
    params = {
        "lat": lat,
        "lon": lon,
        "peakpower": round(kwp, 3),
        "loss": loss,
        "mountingplace": "free",
        "angle": angle,
        "aspect": aspect,
        "pvtechchoice": "crystSi",
        "raddatabase": "PVGIS-SARAH3",
        "usehorizon": 1,
        "pvcalculation": 1,
        # zonder startyear/endyear geeft seriescalc ALLE jaren (2005-2023);
        # met jaar = één representatief jaar (laatste complete jaar SARAH3)
        "startyear": jaar,
        "endyear": jaar,
        "outputformat": "json",
        "browser": 1,
    }
    url = f"{PVGIS}?{urllib.parse.urlencode(params)}"
    laatste = None
    for poging in range(1, pogingen + 1):
        try:
            with urllib.request.urlopen(url, timeout=60) as resp:
                return json.load(resp)
        except Exception as fout:  # noqa: BLE001
            laatste = fout
            print(f"PVGIS poging {poging} mislukt (aspect={aspect}): {fout}")
            time.sleep(5)
    raise RuntimeError(f"PVGIS lukte niet na {pogingen} pogingen: {laatste}")


def verwerk_side(zijde, data, angle, loss, calibratie):
    """Aggregeer de 8760 uurwaarden naar uurProfiel[24] + maandKwh[12] + jaarKwh."""
    hourly = data.get("outputs", {}).get("hourly", [])
    if not hourly:
        raise RuntimeError(f"Geen uurwaarden in PVGIS-response voor {zijde['naam']}")
    uur_profiel = [0.0] * 24
    maand = [0.0] * 12
    totaal = 0.0
    for punt in hourly:
        # TMY-uren lopen vanaf 1 jan 00:00; "P" is AC-vermogen in W
        p_w = float(punt.get("P", 0) or 0)
        kwh = max(0.0, p_w) / 1000.0
        t = punt.get("time", "")
        # time = "20160101:HHMM" (TMY, geen echte datum)
        try:
            uur = int(t[9:11])
            maand_idx = int(t[4:6]) - 1
        except (ValueError, IndexError):
            uur, maand_idx = 0, 0
        uur_profiel[uur] += kwh
        maand[maand_idx] += kwh
        totaal += kwh
    # uurProfiel = gemiddelde per uur-van-de-dag over het opgevraagde jaar
    aantal_dagen = max(1, len(hourly) // 24)
    uur_gem = [uur_profiel[u] / aantal_dagen for u in range(24)]
    k = calibratie
    return {
        "panelen": zijde["panelen"],
        "wp": zijde["wp"],
        "kWp": round(zijde["panelen"] * zijde["wp"] / 1000.0, 3),
        "aspect": zijde["aspect"],
        "jaarKwh": round(totaal * k, 1),
        "maandKwh": [round(m * k, 1) for m in maand],
        "uurProfiel": [round(u, 4) for u in uur_gem],
    }


def main():
    lat = env_float("HOME_LAT", 52.14)
    lon = env_float("HOME_LON", 5.24)
    angle = env_int("DAKHOEK", 60)
    loss = env_int("LOSS", 14)
    calibratie = env_float("CALIBRATIE", 0.93)
    jaar = env_int("JAAR", 2023)  # laatste complete jaar in PVGIS-SARAH3
    zijden = parse_zijden(os.environ.get("ZIJDEN", DEFAULT_ZIJDEN))

    resultaat_zijden = {}
    for i, z in enumerate(zijden):
        if i:
            time.sleep(2)  # freundlich voor de PVGIS-rate-limit
        kwp = z["panelen"] * z["wp"] / 1000.0
        print(f"PVGIS ophalen: {z['naam']} ({z['panelen']}x{z['wp']}Wp = {kwp:.2f} kWp, "
              f"aspect={z['aspect']}, angle={angle}, loss={loss})")
        data = pvgis_series(kwp, z["aspect"], angle, loss, lat, lon, jaar)
        resultaat_zijden[z["naam"]] = verwerk_side(z, data, angle, loss, calibratie)
        print(f"  -> {z['naam']}: {resultaat_zijden[z['naam']]['jaarKwh']} kWh/jaar (gecalibreerd)")

    totaal = {
        "jaarKwh": round(sum(z["jaarKwh"] for z in resultaat_zijden.values()), 1),
        "maandKwh": [round(sum(z["maandKwh"][m] for z in resultaat_zijden.values()), 1) for m in range(12)],
        "uurProfiel": [round(sum(z["uurProfiel"][u] for z in resultaat_zijden.values()), 4) for u in range(24)],
    }
    totaal["maxUurKwh"] = round(max(totaal["uurProfiel"]), 4)

    payload = {
        "updatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00"),
        "bron": "PVGIS v5.3 seriescalc (PVGIS-SARAH3, TMY)",
        "locatie": {"lat": lat, "lon": lon},
        "angle": angle,
        "loss": loss,
        "calibratie": calibratie,
        "zijden": resultaat_zijden,
        "totaal": totaal,
    }
    with open(OUTPUT, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=1)
        handle.write("\n")
    print(f"Opgeslagen: {OUTPUT} — totaal {totaal['jaarKwh']} kWh/jaar, "
          f"max uur {totaal['maxUurKwh']} kWh")


if __name__ == "__main__":
    main()
