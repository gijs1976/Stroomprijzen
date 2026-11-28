import os
import sys

from leapmotor_api import LeapmotorApiClient


def main():
    username = os.environ.get("LEAPMOTOR_USERNAME")
    password = os.environ.get("LEAPMOTOR_PASSWORD")
    pin = os.environ.get("LEAPMOTOR_PIN")
    actie = os.environ.get("ACTIE", "")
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
        vin = vehicles[0].vin

        if actie == "charging-start":
            client.start_charging(vin)
        elif actie == "charging-stop":
            client.stop_charging(vin)
        elif actie == "set-charging-limit":
            percentage = os.environ.get("PERCENTAGE", "").strip()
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
        print(f"Commando {actie} verstuurd naar {vin}")
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
