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
fake_api.LeapmotorApiError = type("LeapmotorApiError", (Exception,), {})
with patch.dict(sys.modules, {"leapmotor_api": fake_api}):
    import c10_adapter


class FakeClient:
    def __init__(self, login_dir, vehicles=None, **kwargs):
        self.login_dir = Path(login_dir)
        self.vehicles = vehicles or [types.SimpleNamespace(vin="c10-vin", car_type="C10")]
        self.device_id_argument = kwargs.get("device_id")
        self.device_id = self.device_id_argument or "stable-device"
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
        self.calls = []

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

    def unlock_vehicle(self, vin):
        self.calls.append(("unlock", vin))
        return {"ok": True}

    def lock_vehicle(self, vin):
        self.calls.append(("lock", vin))
        return {"ok": True}

    def start_charging(self, vin):
        self.calls.append(("start", vin))
        return {"ok": True}

    def close(self):
        self.closed = True
        for file_name in (self.account_cert_file, self.account_key_file):
            if file_name:
                Path(file_name).unlink(missing_ok=True)


class AdapterTest(unittest.TestCase):
    def maak_adapter(self, root, work_name="work", vehicles=None, pin=None, force_login=False):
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
            force_login=force_login,
        )

    def test_sessie_wordt_beveiligd_opgeslagen_en_zonder_login_hersteld(self):
        with tempfile.TemporaryDirectory() as root:
            adapter = self.maak_adapter(root)
            payload = {"soc": 90, "chargeLimit": 95, "dataTimestamp": "2026-12-29T12:00:00Z"}
            with patch.object(c10_adapter, "verzamel_status", return_value=payload) as lees:
                self.assertEqual(adapter.read_status(), payload)
            self.assertEqual(adapter.auth_summary(), {"session": "login", "logins": 1, "refreshes": 0})
            self.assertEqual(lees.call_args.kwargs["pas_herstel_limiet_toe"], True)
            self.assertIs(adapter.client.session_store, adapter.session_store)
            self.assertEqual(adapter.client.session_vin, "c10-vin")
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


    def test_tokenretry_ververst_eenmaal_zonder_volledige_login(self):
        client = object.__new__(c10_adapter.C10ApiClient)
        client.token_refresh = Mock()
        func = Mock(side_effect=[fake_api.LeapmotorApiError("Token is invalid"), "ok"])
        self.assertEqual(client._retry_on_token_expiry(func), "ok")
        client.token_refresh.assert_called_once_with()
        self.assertEqual(func.call_count, 2)

    def test_login_en_refresh_slaan_nieuwe_sessie_onmiddellijk_op(self):
        for method in ("login", "token_refresh"):
            with self.subTest(method=method), tempfile.TemporaryDirectory() as root:
                client = object.__new__(c10_adapter.C10ApiClient)
                client.login_calls = 0
                client.refresh_calls = 0
                client.session_store = Mock()
                client.session_vin = "c10-vin"
                output = Path(root) / "github-output"
                output.touch()
                with (
                    patch.object(
                        fake_api.LeapmotorApiClient,
                        method,
                        return_value=None,
                        create=True,
                    ),
                    patch.dict(os.environ, {"GITHUB_OUTPUT": str(output)}),
                ):
                    getattr(client, method)()
                client.session_store.save.assert_called_once_with(client, "c10-vin")
                self.assertEqual(output.read_text(encoding="utf-8"), "cache-save=true\n")

    def test_mislukte_login_of_refresh_slaat_niets_op(self):
        for method in ("login", "token_refresh"):
            with self.subTest(method=method), tempfile.TemporaryDirectory() as root:
                client = object.__new__(c10_adapter.C10ApiClient)
                client.login_calls = 0
                client.refresh_calls = 0
                client.session_store = Mock()
                client.session_vin = "c10-vin"
                output = Path(root) / "github-output"
                output.touch()
                with (
                    patch.object(
                        fake_api.LeapmotorApiClient,
                        method,
                        side_effect=fake_api.LeapmotorApiError("mislukking"),
                        create=True,
                    ),
                    patch.dict(os.environ, {"GITHUB_OUTPUT": str(output)}),
                ):
                    with self.assertRaises(fake_api.LeapmotorApiError):
                        getattr(client, method)()
                client.session_store.save.assert_not_called()
                self.assertEqual(output.read_text(encoding="utf-8"), "")

    def test_resterende_acties_gebruiken_dezelfde_client(self):
        with tempfile.TemporaryDirectory() as root:
            adapter = self.maak_adapter(root, pin="1234")
            adapter.client = FakeClient(Path(root) / "login")
            adapter.vehicle = types.SimpleNamespace(vin="c10-vin", car_type="C10")
            adapter.target_soc = 97
            with (
                patch.object(adapter, "_wait_for_confirmation", return_value={"ok": True}),
                patch.object(adapter, "_zet_laadplan") as plan,
                patch.object(c10_adapter.time, "sleep"),
            ):
                adapter.execute_command({"action": "wake", "commandId": "wake-1"}, {})
                self.assertEqual(
                    adapter.client.calls,
                    [("unlock", "c10-vin"), ("lock", "c10-vin")],
                )
                adapter.execute_command({"action": "charging-start", "commandId": "start-1"}, {})
                plan.assert_called_with("c10-vin", 97)
                self.assertIn(("start", "c10-vin"), adapter.client.calls)
                adapter.execute_command(
                    {"action": "charging-stop", "commandId": "stop-1"},
                    {"soc": 95},
                )
                plan.assert_called_with("c10-vin", 94)
                with self.assertRaises(RuntimeError):
                    adapter.execute_command(
                        {
                            "action": "cap-limit",
                            "commandId": "cap-1",
                            "capSoc": 94,
                            "baseChargeLimit": 97,
                        },
                        {"soc": 95, "rawChargeLimit": 94},
                    )

    def test_wachten_pollt_tot_de_actie_is_bevestigd(self):
        with tempfile.TemporaryDirectory() as root:
            adapter = self.maak_adapter(root, pin="1234")
            manual = {
                "action": "charging-stop",
                "requestedAt": "2026-12-29T12:00:00+00:00",
            }
            statussen = [
                {"charging": True, "updatedAt": "2026-12-29T12:00:01+00:00"},
                {"charging": False, "updatedAt": "2026-12-29T12:00:06+00:00"},
            ]
            with (
                patch.object(adapter, "read_status", side_effect=statussen) as lees,
                patch.object(c10_adapter.time, "monotonic", side_effect=[0, 1]),
                patch.object(c10_adapter.time, "sleep") as sleep,
            ):
                resultaat = adapter._wait_for_confirmation(manual)
            self.assertEqual(resultaat, statussen[1])
            self.assertEqual(lees.call_count, 2)
            sleep.assert_called_once_with(5)

    def test_force_login_start_met_een_nieuwe_device_id_en_herstel_met_de_bestaande(self):
        with tempfile.TemporaryDirectory() as root:
            adapter = self.maak_adapter(root)
            with patch.object(c10_adapter, "verzamel_status", return_value={"soc": 90}):
                adapter.read_status()
            adapter.close()

            restored = self.maak_adapter(root, work_name="work-2")
            with patch.object(c10_adapter, "verzamel_status", return_value={"soc": 90}):
                restored.read_status()
            self.assertEqual(restored.session_state, "restored")
            self.assertEqual(restored.client.device_id_argument, "stable-device")
            restored.close()

            forced = self.maak_adapter(root, work_name="work-3", force_login=True)
            with patch.object(c10_adapter, "verzamel_status", return_value={"soc": 90}):
                forced.read_status()
            self.assertEqual(forced.session_state, "login")
            self.assertEqual(forced.auth_summary()["logins"], 1)
            self.assertIsNone(forced.client.device_id_argument)
            forced.close()

    def test_auth_summary_toont_alleen_veilige_api_metadata(self):
        with tempfile.TemporaryDirectory() as root:
            adapter = self.maak_adapter(root)
            adapter.client = FakeClient(Path(root) / "login")
            adapter.client.last_api_results = {
                "login": {
                    "http_status": 200,
                    "code": 10001,
                    "message": "Username or password error",
                },
            }
            summary = adapter.auth_summary()
            self.assertEqual(summary["api"]["login"], {
                "httpStatus": 200,
                "code": 10001,
                "message": "credentials geweigerd",
            })

    def test_close_zonder_save_overschrijft_de_cache_niet(self):
        with tempfile.TemporaryDirectory() as root:
            adapter = self.maak_adapter(root)
            adapter.client = FakeClient(Path(root) / "login")
            adapter.client.token = "token-secret"
            adapter.session_store.save = Mock()
            adapter.close(save=False)
            adapter.session_store.save.assert_not_called()
            self.assertTrue(adapter.client is None)


if __name__ == "__main__":
    unittest.main()
