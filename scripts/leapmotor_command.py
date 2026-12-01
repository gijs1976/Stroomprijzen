import json
import os
import sys
import time

from leapmotor_api import LeapmotorApiClient

from leapmotor_status import schrijf_status, verzamel_status

BEVESTIG_TIMEOUT = 30
BEVESTIG_INTERVAL = 5


def bevestigingscontrole(actie, percentage):
    if actie == "set-charging-limit":
        waarde = int(percentage)

        def controle(payload):
            return payload.get("chargeLimit") == waarde

        return controle
    if actie == "charging-start":

        def controle(payload):
            return payload.get("charging") is True

        return controle
    if actie == "charging-stop":

        def controle(payload):
            return payload.get("charging") is False

        return controle
    return None


def lees_en_schrijf_status(client, vehicle, actie, percentage):
    controle = bevestigingscontrole(actie, percentage)
    deadline = time.time() + BEVESTIG_TIMEOUT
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
    if controle is not None and not controle(payload):
        print(f"Auto heeft de wijziging niet binnen {BEVESTIG_TIMEOUT} s bevestigd; status toch weggeschreven")
    schrijf_status(payload)
    return True


def main():
    username = os.environ.get("LEAPMOTOR_USERNAME")
    password = os.environ.get("LEAPMOTOR_PASSWORD")
    pin = os.environ.get("LEAPMOTOR_PIN")
    actie = os.environ.get("ACTIE", "")
    percentage = os.environ.get("PERCENTAGE", "").strip()
    if not username or not password:
        print("LEAPMOTOR_USERNAME of LEAPMOTOR_PASSWORD niet ingesteld; overslaan")
        return 0
    if not pin:
        print("LEAPMOTOR_PIN niet ingesteld; remote-commando's zijn niet mogelijk")
        return 1

    client = LeapmotorApiClient(
        username=username,
        password=password,
        app_cert_path="certs/app_cert.pem",
        app_key_path="certs/app_key.pem",
        operation_password=pin,
    )
    try:
        client.login()
        vehicles = client.get_vehicle_list()
        if not vehicles:
            print("Geen voertuigen gevonden in dit account")
            return 1
        vehicle = vehicles[0]
        vin = vehicle.vin

        if actie == "charging-start":
            antwoord = client.start_charging(vin)
        elif actie == "charging-stop":
            antwoord = client.stop_charging(vin)
        elif actie == "set-charging-limit":
            if not percentage:
                print("Percentage ontbreekt voor set-charging-limit")
                return 1
            waarde = int(percentage)
            if not 50 <= waarde <= 100:
                print(f"Ongeldig percentage: {waarde} (toegestaan 50-100)")
                return 1
            client.set_charge_limit(vin, waarde)
        else:
            print(f"Onbekende actie: {actie}")
            return 1
        if isinstance(antwoord, dict):
            print("Serverantwoord: " + json.dumps(antwoord, default=str)[:400])
        print(f"Commando {actie} verstuurd naar {vin}")
        lees_en_schrijf_status(client, vehicle, actie, percentage)
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
