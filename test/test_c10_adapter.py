import contextlib
import io
import json
import os
import stat
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

fake_api = types.ModuleType("leapmotor_api")


class FakeBaseClient:
    pass


fake_api.LeapmotorApiClient = FakeBaseClient
with patch.dict(sys.modules, {"leapmotor_api": fake_api}):
    import c10_adapter


class FakeClient:
    def __init__(self, login_dir, vehicles=None, **kwargs):
        self.login_dir = Path(login_dir)
        self.vehicles = vehicles or [types.SimpleNamespace(vin="c10-vin", car_type="C10")]
        self.device_id = kwargs.get("device_id") or "stable-device"
        self.user_id = None
        self.token = None
        self.refresh_token = None
        self.sign_ikm = None
        self.sign_salt = None
        self.sign_info = None
        self.account_cert_file = None
        self.account_key_file = None
        self.remote_cert_synced = False
        self._status_path_overrides = {}
        self.login_calls = 0
        self.refresh_calls = 0
        self.closed = False

    def _write_login_files(self):
        self.login_dir.mkdir(parents=True, exist_ok=True)
        self.account_cert_file = str(self.login_dir / "account_cert.pem")
        self.account_key_file = str(self.login_dir / "account_key.pem")
        Path(self.account_cert_file).write_text("account-cert", encoding="utf-8")
        Path(self.account_key_file).write_text("account-key", encoding="utf-8")

    def login(self):
        self.login_calls += 1
        self.user_id = "user-id"
        self.token = "token-secret"
        self.refresh_token = "refresh-secret"
        self.sign_ikm = "ikm-secret"
        self.sign_salt = "salt-secret"
        self.sign_info = "info-secret"
        self._write_login_files()

    def token_refresh(self):
        self.refresh_calls += 1
        self.token = "refreshed-token"

    def get_vehicle_list(self):
        return self.vehicles

    def close(self):
        self.closed = True
        for file_name in (self.account_cert_file, self.account_key_file):
            if file_name:
                Path(file_name).unlink(missing_ok=True)


class AdapterTest(unittest.TestCase):
    def maak_adapter(self, root, work_name="work", vehicles=None, pin=None):
        login_dir = Path(root) / "login"

        def factory(**kwargs):
            return FakeClient(login_dir, vehicles=vehicles, **kwargs)

        store = c10_adapter.SessionStore(Path(root) / "cache", Path(root) / work_name)
        return c10_adapter.C10Adapter(
            store,
            "user@example.com",
            "wachtwoord-geheim",
            pin,
            "app-cert",
            "app-key",
            client_factory=factory,
        )

    def test_sessie_wordt_beveiligd_opgeslagen_en_zonder_login_hersteld(self):
        with tempfile.TemporaryDirectory() as root:
            adapter = self.maak_adapter(root)
            payload = {"soc": 90, "chargeLimit": 95, "dataTimestamp": "2026-12-29T12:00:00Z"}
            with patch.object(c10_adapter, "verzamel_status", return_value=payload) as lees:
                self.assertEqual(adapter.read_status(), payload)
            self.assertEqual(adapter.auth_summary(), {"session": "login", "logins": 1, "refreshes": 0})
            self.assertEqual(lees.call_args.kwargs["pas_herstel_limiet_toe"], True)
            adapter.close()

            cache = Path(root) / "cache"
            with open(cache / "session.json", encoding="utf-8") as handle:
                data = json.load(handle)
            self.assertEqual(data["deviceId"], "stable-device")
            self.assertEqual(data["vin"], "c10-vin")
            self.assertNotIn("username", data)
            self.assertNotIn("password", data)
            self.assertNotIn("pin", data)
            for name in ("session.json", "account_cert.pem", "account_key.pem"):
                self.assertEqual(stat.S_IMODE((cache / name).stat().st_mode), 0o600)

            hersteld = self.maak_adapter(root, work_name="work-2")
            with patch.object(c10_adapter, "verzamel_status", return_value=payload):
                hersteld.read_status()
            self.assertEqual(
                hersteld.auth_summary(),
                {"session": "restored", "logins": 0, "refreshes": 0},
            )
            self.assertEqual(hersteld.client.device_id, "stable-device")
            self.assertEqual(hersteld.client.token, "token-secret")
            hersteld.close()
            self.assertTrue((cache / "account_cert.pem").is_file())
            self.assertTrue((cache / "account_key.pem").is_file())

    def test_beschadigde_sessie_wordt_niet_gebruikt(self):
        with tempfile.TemporaryDirectory() as root:
            cache = Path(root) / "cache"
            cache.mkdir()
            (cache / "session.json").write_text("{ kapot", encoding="utf-8")
            adapter = self.maak_adapter(root)
            with patch.object(c10_adapter, "verzamel_status", return_value={"soc": 90}):
                adapter.read_status()
            self.assertEqual(adapter.auth_summary()["logins"], 1)
            adapter.close()

    def test_doelpresentatie_gebruikt_raw_voor_de_auto_en_doel_voor_de_app(self):
        with tempfile.TemporaryDirectory() as root:
            adapter = self.maak_adapter(root)
            adapter.configureer_doel(97, True)
            with patch.object(
                c10_adapter,
                "verzamel_status",
                return_value={"chargeLimit": 94, "rawChargeLimit": 94, "soc": 95},
            ) as lees:
                payload = adapter.read_status()
            self.assertEqual(payload["chargeLimit"], 97)
            self.assertEqual(payload["rawChargeLimit"], 94)
            self.assertTrue(payload["limietVerlaagd"])
            self.assertEqual(lees.call_args.kwargs["pas_herstel_limiet_toe"], False)
            adapter.close()

    def test_raw_statusprints_komen_niet_in_de_driverlog(self):
        with tempfile.TemporaryDirectory() as root:
            adapter = self.maak_adapter(root)

            def luid_lees(*args, **kwargs):
                print("token-secret en certificaatinhoud")
                return {"soc": 90, "chargeLimit": 95}

            output = io.StringIO()
            with patch.object(c10_adapter, "verzamel_status", side_effect=luid_lees):
                with contextlib.redirect_stdout(output):
                    adapter.read_status()
            self.assertNotIn("token-secret", output.getvalue())
            self.assertNotIn("certificaatinhoud", output.getvalue())
            adapter.close()

    def test_alleen_de_c10_wordt_geselecteerd(self):
        with tempfile.TemporaryDirectory() as root:
            vehicles = [
                types.SimpleNamespace(vin="ander", car_type="T03"),
                types.SimpleNamespace(vin="c10-vin", car_type="C10"),
            ]
            adapter = self.maak_adapter(root, vehicles=vehicles)
            adapter.client = FakeClient(Path(root) / "login", vehicles=vehicles)
            self.assertEqual(adapter._get_vehicle().vin, "c10-vin")

    def test_tokenfout_ververst_eenmaal_zonder_volledige_login(self):
        with tempfile.TemporaryDirectory() as root:
            adapter = self.maak_adapter(root, pin="1234")
            adapter.client = FakeClient(Path(root) / "login")
            adapter.client.token_refresh = Mock()
            adapter.vehicle = types.SimpleNamespace(vin="c10-vin", car_type="C10")
            with patch.object(
                c10_adapter,
                "zet_laadplan",
                side_effect=[Exception("Token is invalid"), {"ok": True}],
            ) as zet:
                resultaat = adapter.set_goal(100, "command-1")
            self.assertEqual(resultaat, {"ok": True})
            self.assertEqual(zet.call_count, 2)
            adapter.client.token_refresh.assert_called_once_with()
            self.assertEqual(adapter.client.login_calls, 0)

    def test_mislukte_refresh_of_andere_fout_wordt_niet_gemaskeerd(self):
        with tempfile.TemporaryDirectory() as root:
            for geval in ("refresh", "ander"):
                with self.subTest(geval=geval):
                    adapter = self.maak_adapter(root, pin="1234")
                    adapter.client = FakeClient(Path(root) / "login")
                    adapter.vehicle = types.SimpleNamespace(vin="c10-vin", car_type="C10")
                    if geval == "refresh":
                        adapter.client.token_refresh = Mock(side_effect=RuntimeError("refresh mislukt"))
                        fout = Exception("Token is invalid")
                    else:
                        adapter.client.token_refresh = Mock()
                        fout = RuntimeError("andere fout")
                    with patch.object(c10_adapter, "zet_laadplan", side_effect=fout) as zet:
                        with self.assertRaises(Exception):
                            adapter.set_goal(100, "command-1")
                    self.assertEqual(zet.call_count, 1)
                    self.assertEqual(adapter.client.login_calls, 0)
                    if geval == "ander":
                        adapter.client.token_refresh.assert_not_called()

    def test_lezen_zonder_pin_maar_geen_doelcommando(self):
        with tempfile.TemporaryDirectory() as root:
            adapter = self.maak_adapter(root, pin=None)
            adapter.client = FakeClient(Path(root) / "login")
            adapter.vehicle = types.SimpleNamespace(vin="c10-vin", car_type="C10")
            with patch.object(c10_adapter, "zet_laadplan") as zet:
                with self.assertRaises(PermissionError):
                    adapter.set_goal(100, "command-1")
            zet.assert_not_called()


if __name__ == "__main__":
    unittest.main()
