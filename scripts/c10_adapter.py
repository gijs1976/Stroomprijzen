import contextlib
import io
import json
import logging
import os
import shutil
import tempfile
from pathlib import Path

from leapmotor_api import LeapmotorApiClient

from c10_bridge import presenteer_doel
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

    def login(self):
        self.login_calls += 1
        super().login()

    def token_refresh(self):
        self.refresh_calls += 1
        super().token_refresh()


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
    ):
        self.session_store = session_store
        self.username = username
        self.password = password
        self.pin = pin
        self.app_cert_path = app_cert_path
        self.app_key_path = app_key_path
        self.client_factory = client_factory
        self.vin = vin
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
        self.client = self.client_factory(
            username=self.username,
            password=self.password,
            app_cert_path=self.app_cert_path,
            app_key_path=self.app_key_path,
            operation_password=self.pin or None,
            device_id=(restored or {}).get("deviceId"),
        )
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

    def set_goal(self, goal, command_id):
        del command_id
        if not self.pin:
            raise PermissionError("LEAPMOTOR_PIN ontbreekt")
        self._ensure_client()
        vin = self._get_vehicle().vin
        try:
            return self._zet_laadplan(vin, goal)
        except Exception as fout:
            if not is_token_fout(fout):
                raise
            self.client.token_refresh()
            return self._zet_laadplan(vin, goal)

    def auth_summary(self):
        return {
            "session": self.session_state,
            "logins": getattr(self.client, "login_calls", 0),
            "refreshes": getattr(self.client, "refresh_calls", 0),
        }

    def close(self):
        if self.client is None:
            return
        client = self.client
        try:
            if getattr(client, "token", None):
                self.session_store.save(client, self.vin)
        finally:
            client.close()
            self.client = None
