import math
import os

RADIUS_KM = 0.25
AARDE_STRAAL_KM = 6371.0


def thuis_punt():
    lat = os.environ.get("HOME_LAT")
    lon = os.environ.get("HOME_LON")
    if not lat or not lon:
        return None
    try:
        return float(lat.replace(",", ".").strip()), float(lon.replace(",", ".").strip())
    except ValueError:
        return None


def afstand_km(lat1, lon1, lat2, lon2):
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2) ** 2
    )
    return 2 * math.asin(math.sqrt(a)) * AARDE_STRAAL_KM


def is_thuis(lat, lon):
    punt = thuis_punt()
    if punt is None:
        return None
    if lat is None or lon is None:
        return None
    return afstand_km(lat, lon, punt[0], punt[1]) <= RADIUS_KM
