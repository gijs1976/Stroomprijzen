import json
import os
import sys
import time

from leapmotor_api import LeapmotorApiClient

from command_queue import heeft_pending_handmatig_commando, log_command_context
from leapmotor_status import schrijf_status, verzamel_status

BEVESTIG_TIMEOUT = 30
BEVESTIG_INTERVAL = 5
LOGIN_RETRY_DELAY = 5
STOP_TIMEOUT = 360
SLIM_STATE = "slim-state.json"


def lees_slim_state():
    try:
        with open(SLIM_STATE, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def sla_slim_state_op(data):
    try:
        with open(SLIM_STATE, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    except OSError as fout:
        print(f"Kon slim-state.json niet schrijven: {fout}")


def bewaar_herstel_limiet(limiet):
    """Onthoud de oorspronkelijke laadlimiet zodat een latere start die kan herstellen."""
    data = lees_slim_state()
    herstel = data.get("limietHerstel")
    if not isinstance(herstel, dict):
        herstel = {}
    herstel["leap"] = int(limiet)
    data["limietHerstel"] = herstel
    sla_slim_state_op(data)
    print(f"Herstel-limiet {int(limiet)}% opgeslagen in slim-state.json")


def pak_herstel_limiet():
    """Haal de opgeslagen herstel-limiet op en ruim hem op (eenmalig gebruiken)."""
    data = lees_slim_state()
    herstel = data.get("limietHerstel")
    if not isinstance(herstel, dict) or herstel.get("leap") is None:
        return None
    waarde = int(herstel["leap"])
    herstel["leap"] = None
    data["limietHerstel"] = herstel
    sla_slim_state_op(data)
    return waarde


def bevestigingscontrole(actie, percentage):
    if actie == "set-charging-limit":
        waarde = int(percentage)

        def controle(payload):
            return payload.get("rawChargeLimit", payload.get("chargeLimit")) == waarde

        return controle
    if actie == "charging-start":

        def controle(payload):
            return payload.get("charging") is True

        return controle
    if actie == "charging-stop":

        def controle(payload):
            return payload.get("charging") is False

        return controle
    if actie == "cap-limit":
        return None
    return None


def huidige_limiet(payload):
    raw = payload.get("rawChargeLimit")
    return payload.get("chargeLimit") if raw is None else raw


def cap_is_verouderd(payload, basis_limiet):
    try:
        basis = int(basis_limiet)
    except (TypeError, ValueError):
        return True
    huidig = huidige_limiet(payload)
    if isinstance(huidig, bool) or not isinstance(huidig, (int, float)):
        return True
    return int(huidig) != basis


def lees_en_schrijf_status(client, vehicle, actie, percentage, timeout=BEVESTIG_TIMEOUT):
    controle = bevestigingscontrole(actie, percentage)
    deadline = time.time() + timeout
    payload = None
    while True:
        try:
            poging = verzamel_status(client, vehicle)
        except Exception as fout:
            print(f"Statuslezen na commando mislukt: {fout}")
            poging = None
        if poging is not None:
            payload = poging
            if controle is None or controle(poging):
                break
        if time.time() >= deadline:
            break
        time.sleep(BEVESTIG_INTERVAL)
    if payload is None:
        print("Geen status kunnen lezen na het commando; de status-workflow doet dit later")
        return False
    bevestigd = controle is None or controle(payload)
    if not bevestigd:
        print(f"Auto heeft de wijziging niet binnen {timeout} s NIET bevestigd; commando telt als mislukt")
    elif actie == "set-charging-limit":
        payload["chargeLimit"] = int(percentage)
        payload.pop("limietVerlaagd", None)
    schrijf_status(payload)
    return bevestigd


def zet_laadplan(client, vin, waarde):
    """Eén gesynchroniseerde SoC-write: chargesoc (plan-doel) én percent
    (chargesocSetting = upper limit in de auto/official app) in cmd 190.
    De C10 accepteert geen waarden < 50, dus clamp; bij <50 valt de auto
    terug op set_charge_limit (alleen chargesoc)."""
    w = min(100, max(50, int(waarde)))
    schedule = client.get_charge_schedule(vin) or {}
    cmd = {
        "chargeEnable": schedule.get("chargeEnable", 0),
        "chargesoc": w,
        "circulation": schedule.get("circulation", 0),
        "cycles": schedule.get("cycles") or "1,2,3,4,5,6,7",
        "endtime": schedule.get("endtime") or "08:00",
        "recharge": schedule.get("recharge", 0),
        "starttime": schedule.get("starttime") or "00:00",
        "percent": w,
    }
    try:
        return client._remote_control(
            vin=vin,
            action="set_charge_schedule",
            cmd_content=json.dumps(cmd, separators=(",", ":")),
        )
    except Exception as fout:
        print(f"plan-write met percent faalde ({fout}); val terug op set_charge_limit")
        return client.set_charge_limit(vin, w)


def is_tijdelijke_login_fout(fout):
    return "failed to issue certificate" in str(fout).lower()


def login_met_retry(client):
    try:
        client.login()
    except Exception as fout:
        if not is_tijdelijke_login_fout(fout):
            raise
        print(f"Leapmotor-certificaat uitgeven mislukt; opnieuw over {LOGIN_RETRY_DELAY} s")
        time.sleep(LOGIN_RETRY_DELAY)
        client.login()


def is_token_fout(fout):
    return "token is invalid" in str(fout).lower()


def zet_laadplan_met_retry(client, vin, waarde):
    try:
        return zet_laadplan(client, vin, waarde)
    except Exception as fout:
        if not is_token_fout(fout):
            raise
        print("Leapmotor-token ongeldig; opnieuw inloggen en één keer opnieuw proberen")
        login_met_retry(client)
        return zet_laadplan(client, vin, waarde)


def bewaar_herstel_limiet_eenmalig(client, vin):
    """Sla het raw plan-doel (chargesoc) op als herstel, maar alleen als er nog
    geen pending herstel is - de status-payload toont tijdens een stop nl. al
    de override-waarde, en die mag niet als 'doel' worden overgenomen."""
    data = lees_slim_state()
    herstel = data.get("limietHerstel")
    if isinstance(herstel, dict) and herstel.get("leap") is not None:
        print(f"Herstel-limiet {herstel['leap']}% al pending; niet overschrijven")
        return
    schedule = client.get_charge_schedule(vin) or {}
    raw = schedule.get("chargesoc")
    if raw is not None:
        bewaar_herstel_limiet(raw)


def main():
    username = os.environ.get("LEAPMOTOR_USERNAME")
    password = os.environ.get("LEAPMOTOR_PASSWORD")
    pin = os.environ.get("LEAPMOTOR_PIN")
    actie = os.environ.get("ACTIE", "")
    percentage = os.environ.get("PERCENTAGE", "").strip()
    log_command_context(actie)
    if not username or not password:
        print("LEAPMOTOR_USERNAME of LEAPMOTOR_PASSWORD niet ingesteld; overslaan")
        return 0
    if not pin:
        print("LEAPMOTOR_PIN niet ingesteld; remote-commando's zijn niet mogelijk")
        return 1

    basis_limiet = None
    if actie == "cap-limit":
        pending = heeft_pending_handmatig_commando("leap")
        if pending is None:
            print("Pending handmatige commando's zijn niet controleerbaar; cap overgeslagen")
            return 1
        if pending:
            print("Handmatig commando pending; cap overgeslagen")
            return 0
        raw_basis = os.environ.get("BASE_CHARGE_LIMIT", "").strip()
        if raw_basis:
            try:
                basis_limiet = int(raw_basis)
            except ValueError:
                print(f"Ongeldige basis-limiet: {raw_basis}")
                return 1

    client = LeapmotorApiClient(
        username=username,
        password=password,
        app_cert_path="certs/app_cert.pem",
        app_key_path="certs/app_key.pem",
        operation_password=pin,
    )
    try:
        login_met_retry(client)
        vehicles = client.get_vehicle_list()
        if not vehicles:
            print("Geen voertuigen gevonden in dit account")
            return 1
        vehicle = vehicles[0]
        vin = vehicle.vin

        if actie == "wake":
            # C10 kent geen aparte wake; unlock+lock wekt de auto betrouwbaar
            # (en laat hem vergrendeld)
            client.unlock_vehicle(vin)
            time.sleep(2)
            client.lock_vehicle(vin)
            print("Wake uitgevoerd (unlock+lock)")
            antwoord = {"wake": "ok"}  # tail logt/print dit; danach status-refresh
        elif actie == "charging-start":
            herstel = pak_herstel_limiet()
            if herstel is not None:
                print(f"Laadlimiet herstellen naar {herstel}% ...")
                limiet_antwoord = zet_laadplan_met_retry(client, vin, herstel)
                if isinstance(limiet_antwoord, dict):
                    print("Serverantwoord (limiet): " + json.dumps(limiet_antwoord, default=str)[:400])
            else:
                print("Geen herstel-limiet opgeslagen; limiet ongewijzigd laten")
            antwoord = client.start_charging(vin)
        elif actie == "charging-stop":
            # Stop via de laadlimiet: de C10 stopt mid-sessie wél wanneer de SOC
            # de limiet bereikt (bewezen 2026-12-04), maar negeert een limiet
            # onder de actuele SOC. Daarom limiet = integer SOC + 1 (altijd boven
            # de interne SOC) en ruim de tijd geven. charge_stop (recht 193) werkt
            # niet voor dit account. De oorspronkelijke limiet wordt bewaard.
            try:
                vooraf = verzamel_status(client, vehicle)
            except Exception as fout:
                print(f"Status lezen vóór stop mislukt: {fout}")
                return 1
            if not vooraf:
                print("Geen status kunnen lezen vóór stop; niets verstuurd")
                return 1
            if vooraf.get("charging") is not True:
                print("Auto laadt niet; stop niet nodig")
                schrijf_status(vooraf)
                return 0
            bewaar_herstel_limiet_eenmalig(client, vin)
            soc = vooraf.get("soc")
            if soc is None:
                print("SOC onbekend; kan limiet niet zetten")
                return 1
            # De C10 accepteert geen laadlimiet onder 50% (cloud wel, auto niet).
            # Clamp op 50: bij SOC > 50 stopt de auto direct (SOC al boven limiet),
            # bij SOC <= 50 laadt hij door tot 50 en stopt daar.
            limiet = min(100, max(50, int(soc) - 1))
            print(f"Laadlimiet (chargesoc) op {limiet}% zetten (SOC {int(soc)}%; min. 50%)")
            antwoord = zet_laadplan_met_retry(client, vin, limiet)
        elif actie == "cap-limit":
            # Preventief: buiten een slim uur de limiet op de actuele SOC zetten
            # zodat de auto niet uit zichzelf kan starten met laden.
            try:
                vooraf = verzamel_status(client, vehicle)
            except Exception as fout:
                print(f"Status lezen mislukt: {fout}")
                return 1
            if not vooraf:
                print("Geen status; cap niet uitgevoerd")
                return 1
            if basis_limiet is not None and cap_is_verouderd(vooraf, basis_limiet):
                huidig = huidige_limiet(vooraf)
                print(f"Doel gewijzigd sinds de slim-beslissing ({basis_limiet}% -> {huidig}%); cap overgeslagen")
                schrijf_status(vooraf)
                return 0
            if vooraf.get("limietVerlaagd"):
                print("Limiet al afgekapt; niets te doen")
                schrijf_status(vooraf)
                return 0
            soc = vooraf.get("soc")
            if soc is None:
                print("SOC onbekend; kan limiet niet afkappen")
                return 1
            doel = int(soc)
            if not 50 <= doel <= 100:
                print(f"SOC {doel}% buiten bereik 50-100; cap overgeslagen")
                schrijf_status(vooraf)
                return 0
            bewaar_herstel_limiet_eenmalig(client, vin)
            print(f"Laadlimiet preventief op {doel}% gezet (buiten slim uur)")
            antwoord = zet_laadplan_met_retry(client, vin, doel)
        elif actie == "set-charging-limit":
            if not percentage:
                print("Percentage ontbreekt voor set-charging-limit")
                return 1
            waarde = int(percentage)
            if not 50 <= waarde <= 100:
                print(f"Ongeldig percentage: {waarde} (toegestaan 50-100)")
                return 1
            antwoord = zet_laadplan_met_retry(client, vin, waarde)
        else:
            print(f"Onbekende actie: {actie}")
            return 1
        if isinstance(antwoord, dict):
            print("Serverantwoord: " + json.dumps(antwoord, default=str)[:400])
        print(f"Commando {actie} verstuurd naar {vin}")
        timeout = STOP_TIMEOUT if actie == "charging-stop" else BEVESTIG_TIMEOUT
        bevestigd = lees_en_schrijf_status(client, vehicle, actie, percentage, timeout)
        if actie == "set-charging-limit":
            if not bevestigd:
                return 1
            bewaar_herstel_limiet(int(percentage))
        elif actie == "wake" and not bevestigd:
            return 1
        elif actie == "charging-stop" and not bevestigd:
            # Stop niet bevestigd (auto laadt door): exit 1 zodat slim_charging.py
            # de actie als mislukt logt, laatsteSlimStop NIET zet en de volgende
            # run automatisch opnieuw charging-stop stuurt (auto laadt nog steeds
            # buiten het blok).
            print("charging-stop niet bevestigd; exit 1 -> wordt automatisch herhaald")
            return 1
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
