import re

VEILIGE_MELDINGEN = {
    "token is invalid": "token is invalid",
    "invalid token": "token is invalid",
    "invalid refresh token": "refresh token geweigerd",
    "refresh token is invalid": "refresh token geweigerd",
    "username or password error": "credentials geweigerd",
    "username or password is incorrect": "credentials geweigerd",
    "invalid username or password": "credentials geweigerd",
    "login failed": "login geweigerd",
    "invalid signature": "handtekening geweigerd",
    "signature expired": "handtekening verlopen",
    "verification code error": "verificatiecode geweigerd",
}

CATEGORIEEN = (
    (r"refresh.*token|token.*refresh", "refresh token geweigerd"),
    (r"\btoken\b", "token geweigerd"),
    (r"password|passwd|username|credential", "credentials geweigerd"),
    (r"verif|captcha", "verificatie vereist"),
    (r"signature|\bsign\b", "handtekening geweigerd"),
    (r"certificat", "certificaat geweigerd"),
    (r"\bpin\b", "PIN geweigerd"),
    (r"permission|\brights?\b", "rechten geweigerd"),
    (r"\bdevice\b", "apparaat geweigerd"),
    (r"frequency|rate.limit|too many", "tijdelijk geblokkeerd"),
)


def veilig_api_bericht(waarde):
    genormaliseerd = " ".join(str(waarde or "").lower().split()).strip(" .")
    if genormaliseerd in VEILIGE_MELDINGEN:
        return VEILIGE_MELDINGEN[genormaliseerd]
    for patroon, categorie in CATEGORIEEN:
        if re.search(patroon, genormaliseerd):
            return categorie
    return "API-melding niet veilig te tonen"


def api_resultaten(client):
    resultaten = getattr(client, "last_api_results", {}) or {}
    samenvatting = {}
    for label, resultaat in resultaten.items():
        if not isinstance(resultaat, dict):
            continue
        veilig_label = label if re.fullmatch(r"[a-z0-9 ]{1,60}", label) else "onbekend"
        http_status = resultaat.get("http_status")
        code = resultaat.get("code")
        samenvatting[veilig_label] = {
            "httpStatus": http_status if isinstance(http_status, int) and not isinstance(http_status, bool) else None,
            "code": code if isinstance(code, int) and not isinstance(code, bool) else None,
            "message": veilig_api_bericht(resultaat.get("message")),
        }
    return samenvatting
