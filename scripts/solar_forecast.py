"""Verwachte zon-opbrengst voor de komende dagen als solar-forecast.json.

Geen klimatologische database (PVGIS) meer nodig: alleen de weersverwachting
van Open-Meteo (gratis, geen key) wordt via pvlib naar het schuine dakvlak
getransponeerd:
  - Open-Meteo hourly: shortwave_radiation (GHI), direct_normal_irradiance (DNI),
    diffuse_radiation (DHI) voor de komende N dagen (default 2)
  - pvlib: zonpositie + Perez-transpositie naar helling/azimuth per dakzijde
  - vermogen: P = POA/1000 x kWp x PR  (PR = real-world performance ratio,
    hier geijkt op de gemeten jaaropbrengst: 0.80)

Output solar-forecast.json:
  { updatedAt, locatie, angle, pr, zijden: {...}, prognoseUren: [[t_ms, kw_oost, kw_west, kw_totaal], ...] }

Environment:
  HOME_LAT, HOME_LON   locatie (secrets)
  ZIJDEN               "oost:14x390:-110,west:16x390:70" (PVGIS aspect: 0=zuid, -90=oost, +90=west)
  DAKHOEK              dakhelling graden (default 60)
  PR                   performance ratio (default 0.79, geijkt op 7600 kWh/jaar bij 11,70 kWp)
  DAGEN                forecast-horizon in dagen (default 2)
"""

import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timezone

OPEN_METEO = "https://api.open-meteo.com/v1/forecast"
OUTPUT = "solar-forecast.json"
DEFAULT_ZIJDEN = "oost:14x390:-110,west:16x390:70"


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


def open_meteo_prognose(zijden, lat, lon, angle, pr, dagen=2):
    """Forecast-uren -> [[t_ms, kw_per_zijde..., kw_totaal], ...] via pvlib."""
    import pandas as pd
    from pvlib.solarposition import get_solarposition
    from pvlib.irradiance import get_total_irradiance, get_extra_radiation

    q = urllib.parse.urlencode(dict(
        latitude=lat, longitude=lon,
        hourly="shortwave_radiation,direct_normal_irradiance,diffuse_radiation",
        forecast_days=dagen, timezone="Europe/Amsterdam",
    ))
    with urllib.request.urlopen(f"{OPEN_METEO}?{q}", timeout=60) as resp:
        data = json.load(resp)
    h = data["hourly"]
    idx = pd.date_range(h["time"][0], periods=len(h["time"]), freq="h", tz="Europe/Amsterdam")
    wx = pd.DataFrame({
        "ghi": h["shortwave_radiation"],
        "dni": h["direct_normal_irradiance"],
        "dhi": h["diffuse_radiation"],
    }, index=idx)
    solpos = get_solarposition(idx, lat, lon)
    dni_extra = get_extra_radiation(idx)
    vermogen = {}
    for z in zijden:
        kwp = z["panelen"] * z["wp"] / 1000.0
        # pvlib surface_azimuth: 180 = zuid; PVGIS aspect: 0 = zuid
        poa = get_total_irradiance(
            angle, z["aspect"] + 180,
            solpos["apparent_zenith"], solpos["azimuth"],
            wx["dni"], wx["ghi"], wx["dhi"],
            dni_extra=dni_extra, model="perez",
        )
        vermogen[z["naam"]] = poa["poa_global"].fillna(0).clip(lower=0) / 1000.0 * kwp * pr
    namen = [z["naam"] for z in zijden]
    prognose = []
    for ts in idx:
        t_ms = int(ts.timestamp() * 1000)
        kws = [round(float(vermogen[n][ts]), 3) for n in namen]
        prognose.append([t_ms] + kws + [round(sum(kws), 3)])
    return prognose


def main():
    lat = env_float("HOME_LAT", 52.14)
    lon = env_float("HOME_LON", 5.24)
    angle = env_int("DAKHOEK", 60)
    pr = env_float("PR", 0.79)
    dagen = env_int("DAGEN", 2)
    zijden = parse_zijden(os.environ.get("ZIJDEN", DEFAULT_ZIJDEN))

    print(f"Open-Meteo prognose: {dagen} dagen, {lat},{lon}, angle={angle}, PR={pr}, "
          f"zijden={[(z['naam'], z['panelen'], z['wp'], z['aspect']) for z in zijden]}")
    prognose = open_meteo_prognose(zijden, lat, lon, angle, pr, dagen)
    vandaag = sum(r[-1] for r in prognose[:24])
    print(f"  -> {len(prognose)} uur prognose, eerste 24u: {vandaag:.1f} kWh")

    # Bewaar ook de voorspelling van de afgelopen dagen (chart toont ze dan
    # nog bij terugkijken): merge met bestaand solar-forecast.json, nieuwe
    # waarden winnen per uur-bucket; retentie 7 dagen.
    if os.path.exists(OUTPUT):
        try:
            with open(OUTPUT, encoding="utf-8") as handle:
                oud = json.load(handle)
            oude_uren = oud.get("prognoseUren")
            if isinstance(oude_uren, list):
                samen = {int(r[0]): r for r in oude_uren
                         if isinstance(r, list) and r and isinstance(r[0], (int, float))}
                for r in prognose:
                    samen[int(r[0])] = r
                drempel = int(datetime.now(timezone.utc).timestamp() * 1000) - 7 * 24 * 3600 * 1000
                prognose = [samen[t] for t in sorted(samen) if t >= drempel]
                print(f"  -> gemerged met vorige forecast: {len(prognose)} uur (retentie 7d)")
        except (OSError, ValueError, TypeError) as fout:
            print(f"  -> merge met oude forecast mislukt ({fout}); alleen nieuwe uren")

    payload = {
        "updatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00"),
        "bron": f"Open-Meteo forecast {dagen}d + pvlib Perez transpositie",
        "locatie": {"lat": lat, "lon": lon},
        "angle": angle,
        "pr": pr,
        "zijden": {z["naam"]: {
            "panelen": z["panelen"], "wp": z["wp"],
            "kWp": round(z["panelen"] * z["wp"] / 1000.0, 3),
            "aspect": z["aspect"],
        } for z in zijden},
        "prognoseUren": prognose,  # [[t_ms, kw_oost, kw_west, kw_totaal], ...]
    }
    with open(OUTPUT, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=1)
        handle.write("\n")
    print(f"Opgeslagen: {OUTPUT}")


if __name__ == "__main__":
    main()
