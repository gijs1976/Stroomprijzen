import contextlib
import io
import json
import logging
import os
import shutil
import tempfile
import time
from pathlib import Path

from leapmotor_api import LeapmotorApiClient, LeapmotorApiError

from c10_bridge import presenteer_doel
from c10_diagnostics import api_resultaten
from c10_goal import (
    COMMAND_TIMEOUTS,
    actual_goal_value,
    cap_soc_voor_status,
    command_action,
    measurement_confirms,
)
from leapmotor_command import is_token_fout, zet_laadplan
from leapmotor_status import verzamel_status

logging.getLogger("leapmotor_api").setLevel(logging.CRITICAL)

SESSION_VERSION = 1
AUTH_FIELDS = {
    "deviceId": "device_id",
    "userId": "user_id",
    "token": "token",
    "refreshToken": "refresh_token",
    "signIkm": "sign_ikm",
    "signSalt": "sign_salt",
    "signInfo": "sign_info",
}
REQUIRED_AUTH_FIELDS = ("deviceId", "userId", "token", "signIkm", "signSalt", "signInfo")


class C10ApiClient(LeapmotorApiClient):
    def __init__(self, *args, **kwargs):
        self.login_calls = 0
        self.refresh_calls = 0
        super().__init__(*args, **kwargs)

    def _save_session(self):
        store = getattr(self, "session_store", None)
        if store is None:
            return
        store.save(self, getattr(self, "session_vin", None))
        output = os.environ.get("GITHUB_OUTPUT")
        if output:
            with open(output, "a", encoding="utf-8") as handle:
                handle.write("cache-save=true\n")

    def login(self):
        self.login_calls += 1
        super().login()
        self._save_session()

    def token_refresh(self):
        self.refresh_calls += 1
        super().token_refresh()
        self._save_session()

    def _retry_on_token_expiry(self, func, *args, **kwargs):
        try:
            return func(*args, **kwargs)
        except LeapmotorApiError as fout:
            if "token" not in str(fout).lower():
                raise
            self.token_refresh()
            return func(*args, **kwargs)


class SessionStore:
    def __init__(self, cache_dir, work_dir):
        self.cache_dir = Path(cache_dir)
        self.work_dir = Path(work_dir)
        self.session_path = self.cache_dir / "session.json"
        self.cert_path = self.cache_dir / "account_cert.pem"
        self.key_path = self.cache_dir / "account_key.pem"

    def load(self):
        try:
            with open(self.session_path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError, TypeError):
            return None
        if not isinstance(data, dict) or data.get("version") != SESSION_VERSION:
            return None
        if any(not isinstance(data.get(field), str) or not data.get(field) for field in REQUIRED_AUTH_FIELDS):
            return None
        if not isinstance(data.get("refreshToken", ""), str):
            return None
        if not self.cert_path.is_file() or not self.key_path.is_file():
            return None
        self.work_dir.mkdir(parents=True, exist_ok=True)
        work_cert = self.work_dir / "account_cert.pem"
        work_key = self.work_dir / "account_key.pem"
        try:
            shutil.copyfile(self.cert_path, work_cert)
            shutil.copyfile(self.key_path, work_key)
            os.chmod(work_cert, 0o600)
            os.chmod(work_key, 0o600)
        except OSError:
            return None
        data["accountCertFile"] = str(work_cert)
        data["accountKeyFile"] = str(work_key)
        return data

    def save(self, client, vin=None):
        values = {field: getattr(client, attribute, None) for field, attribute in AUTH_FIELDS.items()}
        if any(not isinstance(values.get(field), str) or not values.get(field) for field in REQUIRED_AUTH_FIELDS):
            raise ValueError("Onvolledige C10-sessie")
        if not isinstance(values.get("refreshToken"), str):
            values["refreshToken"] = ""
        cert_file = getattr(client, "account_cert_file", None)
        key_file = getattr(client, "account_key_file", None)
        if not cert_file or not key_file or not Path(cert_file).is_file() or not Path(key_file).is_file():
            raise ValueError("C10-accountcertificaat ontbreekt")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._copy_secret(cert_file, self.cert_path)
        self._copy_secret(key_file, self.key_path)
        data = {
            "version": SESSION_VERSION,
            **values,
            "remoteCertSynced": bool(getattr(client, "remote_cert_synced", False)),
            "statusPathOverrides": dict(getattr(client, "_status_path_overrides", {}) or {}),
            "vin": vin,
        }
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=self.cache_dir,
            prefix="session.",
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.chmod(temporary, 0o600)
        os.replace(temporary, self.session_path)

    @staticmethod
    def _copy_secret(source, destination):
        with tempfile.NamedTemporaryFile(
            "wb",
            dir=destination.parent,
            prefix=destination.name + ".",
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            with open(source, "rb") as source_handle:
                shutil.copyfileobj(source_handle, handle)
        os.chmod(temporary, 0o600)
        os.replace(temporary, destination)


class C10Adapter:
    def __init__(
        self,
        session_store,
        username,
        password,
        pin,
        app_cert_path,
        app_key_path,
        client_factory=C10ApiClient,
        vin=None,
        force_login=False,
    ):
        self.session_store = session_store
        self.username = username
        self.password = password
        self.pin = pin
        self.app_cert_path = app_cert_path
        self.app_key_path = app_key_path
        self.client_factory = client_factory
        self.vin = vin
        self.force_login = bool(force_login)
        self.client = None
        self.vehicle = None
        self.session_state = "new"
        self.target_soc = None
        self.slim_actief = False

    def configureer_doel(self, target_soc, slim_actief):
        self.target_soc = target_soc
        self.slim_actief = bool(slim_actief)

    def _ensure_client(self):
        if self.client is not None:
            return
        restored = self.session_store.load()
        device_id = (restored or {}).get("deviceId")
        if self.force_login:
            restored = None
            device_id = None
        self.client = self.client_factory(
            username=self.username,
            password=self.password,
            app_cert_path=self.app_cert_path,
            app_key_path=self.app_key_path,
            operation_password=self.pin or None,
            device_id=device_id,
        )
        self.client.session_store = self.session_store
        self.client.session_vin = self.vin
        if restored is None:
            self.session_state = "login"
            self.client.login()
            return
        for field, attribute in AUTH_FIELDS.items():
            setattr(self.client, attribute, restored.get(field) or "")
        self.client.account_cert_file = restored["accountCertFile"]
        self.client.account_key_file = restored["accountKeyFile"]
        self.client.remote_cert_synced = bool(restored.get("remoteCertSynced"))
        self.client._status_path_overrides = dict(restored.get("statusPathOverrides") or {})
        self.vin = self.vin or restored.get("vin")
        self.client.session_vin = self.vin
        self.session_state = "restored"

    def _get_vehicle(self):
        if self.vehicle is not None:
            return self.vehicle
        vehicles = self.client.get_vehicle_list() or []
        if self.vin:
            matches = [vehicle for vehicle in vehicles if vehicle.vin == self.vin]
        else:
            matches = [
                vehicle
                for vehicle in vehicles
                if str(getattr(vehicle, "car_type", "")).strip().lower() == "c10"
            ]
        if len(matches) != 1:
            raise RuntimeError("C10-voertuig niet uniek gevonden")
        self.vehicle = matches[0]
        self.vin = self.vehicle.vin
        self.client.session_vin = self.vin
        return self.vehicle

    def read_status(self):
        self._ensure_client()
        vehicle = self._get_vehicle()
        with contextlib.redirect_stdout(io.StringIO()):
            payload = verzamel_status(
                self.client,
                vehicle,
                pas_herstel_limiet_toe=self.target_soc is None,
            )
        if payload is None:
            raise RuntimeError("Geen C10-status ontvangen")
        if self.target_soc is not None:
            payload = presenteer_doel(payload, self.target_soc, self.slim_actief)
        return payload

    def _zet_laadplan(self, vin, goal):
        with contextlib.redirect_stdout(io.StringIO()):
            return zet_laadplan(self.client, vin, goal)

    def _require_pin(self):
        if not self.pin:
            raise PermissionError("LEAPMOTOR_PIN ontbreekt")

    def _met_token_refresh(self, func):
        try:
            return func()
        except Exception as fout:
            if not is_token_fout(fout):
                raise
            self.client.token_refresh()
            return func()

    def set_goal(self, goal, command_id):
        del command_id
        self._require_pin()
        self._ensure_client()
        vin = self._get_vehicle().vin
        return self._met_token_refresh(lambda: self._zet_laadplan(vin, goal))

    def execute_command(self, manual, measurement):
        self._require_pin()
        self._ensure_client()
        action = command_action(manual)
        vin = self._get_vehicle().vin
        if action == "set-goal":
            self.set_goal(manual["goalSoc"], manual["commandId"])
        elif action == "wake":
            self._met_token_refresh(lambda: self.client.unlock_vehicle(vin))
            time.sleep(2)
            self._met_token_refresh(lambda: self.client.lock_vehicle(vin))
        elif action == "charging-start":
            if self.target_soc is not None:
                self._met_token_refresh(lambda: self._zet_laadplan(vin, self.target_soc))
            self._met_token_refresh(lambda: self.client.start_charging(vin))
        elif action in ("charging-stop", "cap-limit"):
            cap = cap_soc_voor_status(measurement)
            if cap is None:
                raise RuntimeError("SOC ontbreekt voor een veilige cap")
            if action == "cap-limit":
                basis = manual.get("baseChargeLimit")
                if basis is not None and actual_goal_value(measurement) != basis:
                    raise RuntimeError("Cap-basis is gewijzigd; commando niet verstuurd")
                if cap != manual.get("capSoc"):
                    raise RuntimeError("Cap-doel is gewijzigd; commando niet verstuurd")
            self._met_token_refresh(lambda: self._zet_laadplan(vin, cap))
        else:
            raise ValueError(f"Onbekende C10-actie: {action}")
        return self._wait_for_confirmation(manual)

    def _wait_for_confirmation(self, manual):
        action = command_action(manual)
        deadline = time.monotonic() + COMMAND_TIMEOUTS[action]
        while True:
            status = self.read_status()
            if measurement_confirms(manual, status):
                return status
            if time.monotonic() >= deadline:
                return status
            time.sleep(5)

    def auth_summary(self):
        summary = {
            "session": self.session_state,
            "logins": getattr(self.client, "login_calls", 0),
            "refreshes": getattr(self.client, "refresh_calls", 0),
        }
        api = api_resultaten(self.client)
        if api:
            summary["api"] = api
        return summary

    def close(self, save=True):
        if self.client is None:
            return
        client = self.client
        try:
            if save and getattr(client, "token", None):
                self.session_store.save(client, self.vin)
        finally:
            client.close()
            self.client = None
