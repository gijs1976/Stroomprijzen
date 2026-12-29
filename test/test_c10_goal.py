import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import c10_goal


T0 = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)


def tijd(waarde):
    return waarde.isoformat()


def maak_desired(actual=None, command_id="manual-100", goal=100, requested=T0):
    return c10_goal.new_desired(
        {}, actual or {}, command_id, goal, tijd(requested)
    )


def maak_actual(
    status_version=2,
    command_id="oud",
    command_status="confirmed",
    charge_limit=95,
    data_timestamp=T0 - timedelta(minutes=1),
    updated_at=T0 - timedelta(minutes=1),
):
    return {
        "car": "c10",
        "statusVersion": status_version,
        "sourceRunId": "oude-run",
        "lastCommandId": command_id,
        "commandStatus": command_status,
        "chargeLimit": charge_limit,
        "soc": 90,
        "dataTimestamp": tijd(data_timestamp) if data_timestamp else None,
        "updatedAt": tijd(updated_at) if updated_at else None,
    }


class NepAdapter:
    def __init__(
        self,
        charge_limit=95,
        data_timestamp=T0 + timedelta(minutes=1),
        fail_read=None,
        fail_set=None,
        no_change=False,
    ):
        self.charge_limit = charge_limit
        self.data_timestamp = data_timestamp
        self.fail_read = fail_read
        self.fail_set = fail_set
        self.no_change = no_change
        self.read_calls = 0
        self.set_calls = 0
        self.command_ids = []

    def read_status(self):
        self.read_calls += 1
        if self.fail_read:
            raise self.fail_read
        return {
            "chargeLimit": self.charge_limit,
            "soc": 90,
            "charging": False,
            "rangeKm": 123,
            "dataTimestamp": tijd(self.data_timestamp),
        }

    def set_goal(self, goal, command_id):
        self.set_calls += 1
        self.command_ids.append(command_id)
        if self.fail_set:
            raise self.fail_set
        if not self.no_change:
            self.charge_limit = goal


class DesiredTest(unittest.TestCase):
    def test_handmatig_heeft_voorrang_en_verhoogt_de_versie(self):
        huidig = {
            "car": "c10",
            "desiredVersion": 3,
            "manual": {
                "commandId": "manual-80",
                "goalSoc": 80,
                "requestedAt": tijd(T0 - timedelta(minutes=1)),
            },
            "slim": {"enabled": True, "goalSoc": 70},
        }
        desired = c10_goal.new_desired(
            huidig,
            {"statusVersion": 7},
            "manual-100",
            100,
            tijd(T0),
        )

        self.assertEqual(desired["desiredVersion"], 4)
        self.assertEqual(desired["manual"]["baseStatusVersion"], 7)
        self.assertEqual(desired["slim"], huidig["slim"])
        self.assertEqual(c10_goal.select_goal(desired), 100)

    def test_slim_wordt_gebruikt_zonder_handmatig_doel(self):
        desired = {"manual": {}, "slim": {"enabled": True, "goalSoc": 80}}
        self.assertEqual(c10_goal.select_goal(desired), 80)
        self.assertIsNone(c10_goal.select_goal({"manual": {}, "slim": {}}))

    def test_oudere_update_wordt_geweigerd(self):
        huidig = maak_desired()
        with self.assertRaises(c10_goal.StaleUpdate):
            c10_goal.new_desired(
                huidig, {}, "manual-90", 90, tijd(T0 - timedelta(seconds=1))
            )
        for goal in (49, 101, 95.5, True):
            with self.subTest(goal=goal), self.assertRaises(ValueError):
                c10_goal.new_desired({}, {}, "manual-x", goal, tijd(T0))
        with self.assertRaises(ValueError):
            c10_goal.new_desired({}, {}, "", 95, tijd(T0))

    def test_command_id_is_idempotent_maar_niet_herbruikbaar(self):
        huidig = maak_desired()
        exact = c10_goal.new_desired(huidig, {}, "manual-100", 100, tijd(T0))
        self.assertEqual(exact, huidig)
        self.assertEqual(exact["desiredVersion"], 1)
        for goal, requested in ((95, T0), (100, T0 + timedelta(seconds=1))):
            with self.subTest(goal=goal, requested=requested), self.assertRaises(ValueError):
                c10_goal.new_desired(
                    huidig, {}, "manual-100", goal, tijd(requested)
                )


    def test_andere_acties_behouden_het_target_en_valideren_hun_velden(self):
        huidig = {
            "desiredVersion": 2,
            "target": {"goalSoc": 97, "source": "manual"},
            "manual": {},
            "slim": {"enabled": True},
        }
        wake = c10_goal.new_desired(
            huidig, {"statusVersion": 7}, "slim-wake", None, tijd(T0),
            action="wake", source="slim",
        )
        self.assertEqual(wake["target"], huidig["target"])
        self.assertEqual(wake["manual"]["action"], "wake")
        self.assertEqual(wake["manual"]["source"], "slim")
        self.assertNotIn("goalSoc", wake["manual"])
        cap = c10_goal.new_desired(
            huidig, {"statusVersion": 7}, "slim-cap", None, tijd(T0),
            action="cap-limit", cap_soc=94, base_charge_limit=97, source="slim",
        )
        self.assertEqual(cap["manual"]["capSoc"], 94)
        self.assertEqual(cap["manual"]["baseChargeLimit"], 97)
        for kwargs in (
            {"action": "onbekend"},
            {"action": "wake", "goal_soc": 97},
            {"action": "cap-limit"},
            {"action": "cap-limit", "cap_soc": 49},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                goal = kwargs.pop("goal_soc", None)
                c10_goal.new_desired(
                    {}, {}, "cmd-x", goal, tijd(T0), **kwargs
                )


class CommandStateTest(unittest.TestCase):
    def setUp(self):
        self.online = maak_actual(status_version=4)
        self.desired = maak_desired(self.online)

    def test_nieuwe_aanvraag_is_pending(self):
        self.assertEqual(
            c10_goal.evaluate_command(self.desired, self.online), "pending"
        )
        self.assertEqual(c10_goal.evaluate_command({"manual": {}}, {}), "idle")

    def test_passende_bevestiging_en_fout(self):
        bevestigd = maak_actual(
            status_version=5,
            command_id="manual-100",
            charge_limit=100,
            data_timestamp=T0 + timedelta(seconds=5),
            updated_at=T0 + timedelta(seconds=5),
        )
        mislukt = maak_actual(
            status_version=5,
            command_id="manual-100",
            command_status="failed",
            data_timestamp=T0 - timedelta(minutes=1),
        )
        abweichend = maak_actual(
            status_version=5,
            command_id="manual-100",
            charge_limit=95,
            data_timestamp=T0 + timedelta(seconds=5),
            updated_at=T0 + timedelta(seconds=5),
        )
        self.assertEqual(c10_goal.evaluate_command(self.desired, bevestigd), "confirmed")
        self.assertEqual(c10_goal.evaluate_command(self.desired, mislukt), "failed")
        self.assertEqual(c10_goal.evaluate_command(self.desired, abweichend), "failed")

    def test_passende_readback_bevestigt_ondanks_oude_auto_meettijd(self):
        actual = maak_actual(
            status_version=5,
            command_id="manual-100",
            charge_limit=100,
            data_timestamp=T0 - timedelta(minutes=6),
            updated_at=T0 + timedelta(seconds=5),
        )
        self.assertEqual(c10_goal.evaluate_command(self.desired, actual), "confirmed")

    def test_late_of_oude_status_bevestigt_niet(self):
        gevallen = [
            maak_actual(
                status_version=4,
                command_id="manual-100",
                charge_limit=100,
                data_timestamp=T0 + timedelta(seconds=5),
            ),
            maak_actual(
                status_version=5,
                command_id="manual-100",
                charge_limit=100,
                data_timestamp=T0 - timedelta(seconds=1),
            ),
            maak_actual(
                status_version=5,
                command_id="manual-100",
                charge_limit=100,
                data_timestamp=T0 + timedelta(seconds=5),
                updated_at=T0 - timedelta(seconds=1),
            ),
            maak_actual(
                status_version=3,
                command_id="ander",
                charge_limit=100,
                data_timestamp=T0 + timedelta(seconds=5),
            ),
            maak_actual(
                status_version=5,
                command_id="ander",
                charge_limit=100,
                data_timestamp=T0 - timedelta(seconds=1),
            ),
        ]
        for actual in gevallen:
            with self.subTest(actual=actual):
                self.assertEqual(
                    c10_goal.evaluate_command(self.desired, actual), "pending"
                )

    def test_latere_onafhankelijke_meting_kan_bevestigen(self):
        actual = maak_actual(
            status_version=5,
            command_id="ander",
            charge_limit=100,
            data_timestamp=T0 + timedelta(seconds=5),
        )
        self.assertEqual(c10_goal.evaluate_command(self.desired, actual), "confirmed")
        actual["chargeLimit"] = 95
        self.assertEqual(c10_goal.evaluate_command(self.desired, actual), "pending")

    def test_merge_bewaart_nieuwere_online_status(self):
        online = maak_actual(status_version=5, charge_limit=95)
        lagere_versie = maak_actual(status_version=4, charge_limit=100)
        oudere_meting = maak_actual(
            status_version=6,
            charge_limit=100,
            data_timestamp=T0 - timedelta(minutes=2),
        )
        self.assertIs(c10_goal.merge_actual(online, lagere_versie), online)
        self.assertIs(c10_goal.merge_actual(online, oudere_meting), online)

    def test_merge_bewaart_ook_een_nieuwere_readback_tijd(self):
        online = maak_actual(
            status_version=5,
            data_timestamp=T0,
            updated_at=T0 + timedelta(seconds=5),
        )
        kandidaat = maak_actual(
            status_version=6,
            data_timestamp=T0 + timedelta(seconds=1),
            updated_at=T0 - timedelta(seconds=1),
        )
        self.assertIs(c10_goal.merge_actual(online, kandidaat), online)


    def test_cap_en_laadacties_bevestigen_op_hun_eigen_status(self):
        gevallen = (
            ("cap-limit", {"cap_soc": 94}, {"chargeLimit": 94}, {"chargeLimit": 97}),
            ("charging-start", {}, {"charging": True}, {"charging": False}),
            ("charging-stop", {}, {"charging": False}, {"charging": True}),
            ("wake", {}, {"asleep": False}, {"asleep": True}),
        )
        for action, extra, goed, fout in gevallen:
            with self.subTest(action=action):
                desired = c10_goal.new_desired(
                    {}, self.online, f"cmd-{action}", None, tijd(T0),
                    action=action, source="slim", **extra,
                )
                basis = {
                    "status_version": 5,
                    "command_id": f"cmd-{action}",
                    "updated_at": T0 + timedelta(seconds=5),
                    "data_timestamp": T0 + timedelta(seconds=5),
                }
                bevestigd = {**maak_actual(**basis), **goed}
                mislukt = {**maak_actual(**basis), **fout}
                self.assertEqual(c10_goal.evaluate_command(desired, bevestigd), "confirmed")
                self.assertEqual(c10_goal.evaluate_command(desired, mislukt), "failed")


class DriverTest(unittest.TestCase):
    def setUp(self):
        self.online = maak_actual(status_version=2)
        self.desired = maak_desired(self.online)
        self.nu = T0 + timedelta(minutes=2)

    def test_oudere_online_snapshot_start_geen_driver(self):
        desired = maak_desired(maak_actual(status_version=3))
        adapter = NepAdapter()
        actual, state = c10_goal.run_c10_goal(
            desired, self.online, adapter, "run-1", self.nu
        )
        self.assertIs(actual, self.online)
        self.assertEqual(state, "stale")
        self.assertEqual(adapter.read_calls, 0)
        self.assertEqual(adapter.set_calls, 0)

    def test_fake_driver_publiceert_passende_bevestiging(self):
        adapter = NepAdapter()
        actual, state = c10_goal.run_c10_goal(
            self.desired, self.online, adapter, "run-1", self.nu
        )

        self.assertEqual(state, "confirmed")
        self.assertEqual(actual["statusVersion"], 4)
        self.assertEqual(actual["sourceRunId"], "run-1")
        self.assertEqual(actual["lastCommandId"], "manual-100")
        self.assertEqual(actual["commandStatus"], "confirmed")
        self.assertEqual(actual["chargeLimit"], 100)
        self.assertEqual(actual["charging"], False)
        self.assertEqual(actual["rangeKm"], 123)
        self.assertEqual(adapter.read_calls, 2)
        self.assertEqual(adapter.set_calls, 1)
        self.assertEqual(adapter.command_ids, ["manual-100"])

    def test_verse_readback_bevestigt_gecachte_auto_data(self):
        online = maak_actual(
            status_version=2,
            data_timestamp=T0 - timedelta(minutes=10),
            updated_at=T0 - timedelta(minutes=10),
        )
        desired = maak_desired(online)
        adapter = Mock()
        adapter.read_status.side_effect = [
            {
                "chargeLimit": 95,
                "soc": 90,
                "dataTimestamp": tijd(T0 - timedelta(minutes=6)),
                "updatedAt": tijd(T0 + timedelta(seconds=30)),
            },
            {
                "chargeLimit": 100,
                "soc": 90,
                "dataTimestamp": tijd(T0 - timedelta(minutes=6)),
                "updatedAt": tijd(T0 + timedelta(minutes=1)),
            },
        ]
        publisher = Mock()
        actual, state = c10_goal.run_c10_goal(
            desired,
            online,
            adapter,
            "run-cached",
            T0 + timedelta(minutes=2),
            running_publisher=publisher,
        )
        self.assertEqual(state, "confirmed")
        self.assertEqual(actual["dataTimestamp"], tijd(T0 - timedelta(minutes=6)))
        self.assertEqual(actual["updatedAt"], tijd(T0 + timedelta(minutes=1)))
        self.assertEqual(c10_goal.evaluate_command(desired, actual), "confirmed")
        publisher.assert_called_once()
        self.assertEqual(publisher.call_args.args[0]["commandStatus"], "running")

    def test_adapterfout_wordt_failed_zonder_ruwe_foutmelding(self):
        for plek in ("read", "set"):
            with self.subTest(plek=plek):
                adapter = NepAdapter(
                    fail_read=RuntimeError("geheim-leesdetails") if plek == "read" else None,
                    fail_set=RuntimeError("geheim-setdetails") if plek == "set" else None,
                )
                actual, state = c10_goal.run_c10_goal(
                    self.desired, self.online, adapter, "run-1", self.nu
                )
                self.assertEqual(state, "failed")
                self.assertEqual(actual["commandStatus"], "failed")
                self.assertEqual(actual["error"], "RuntimeError")
                vorige_update = self.online["updatedAt"] if plek == "read" else tijd(self.nu)
                self.assertGreater(
                    c10_goal.parse_time(actual["updatedAt"]),
                    c10_goal.parse_time(vorige_update),
                )
                self.assertNotIn("geheim", json.dumps(actual))

    def test_onbevestigd_doel_wordt_failed(self):
        adapter = NepAdapter(no_change=True)
        actual, state = c10_goal.run_c10_goal(
            self.desired, self.online, adapter, "run-1", self.nu
        )
        self.assertEqual(state, "failed")
        self.assertEqual(actual["commandStatus"], "failed")
        self.assertEqual(actual["chargeLimit"], 95)
        self.assertEqual(actual["error"], "goal not confirmed")

    def test_verse_running_status_voorkomt_dubbel_commando(self):
        running = maak_actual(
            status_version=3,
            command_id="manual-100",
            command_status="running",
            data_timestamp=T0 + timedelta(seconds=30),
            updated_at=self.nu - timedelta(seconds=60),
        )
        adapter = NepAdapter()
        actual, state = c10_goal.run_c10_goal(
            self.desired, running, adapter, "run-2", self.nu
        )
        self.assertIs(actual, running)
        self.assertEqual(state, "pending")
        self.assertEqual(adapter.read_calls, 0)
        self.assertEqual(adapter.set_calls, 0)

    def test_verlopen_running_status_mag_herstellen(self):
        running = maak_actual(
            status_version=3,
            command_id="manual-100",
            command_status="running",
            data_timestamp=T0 - timedelta(minutes=1),
            updated_at=self.nu - timedelta(seconds=901),
        )
        adapter = NepAdapter()
        actual, state = c10_goal.run_c10_goal(
            self.desired, running, adapter, "run-2", self.nu
        )
        self.assertEqual(state, "confirmed")
        self.assertEqual(actual["statusVersion"], 5)
        self.assertEqual(adapter.set_calls, 1)

    def test_gewijzigd_doel_na_set_publiceert_geen_bevestiging(self):
        adapter = NepAdapter()
        controles = iter([True, True, False])
        actual, state = c10_goal.run_c10_goal(
            self.desired,
            self.online,
            adapter,
            "run-1",
            self.nu,
            desired_guard=lambda command_id: next(controles),
        )
        self.assertEqual(state, "stale")
        self.assertEqual(actual["commandStatus"], "running")
        self.assertEqual(actual["statusVersion"], 3)
        self.assertEqual(adapter.set_calls, 1)

    def test_gewijzigd_doel_voor_set_voorkomt_commando(self):
        adapter = NepAdapter()
        controles = iter([True, False])
        actual, state = c10_goal.run_c10_goal(
            self.desired,
            self.online,
            adapter,
            "run-1",
            self.nu,
            desired_guard=lambda command_id: next(controles),
        )
        self.assertEqual(state, "stale")
        self.assertEqual(actual["commandStatus"], "running")
        self.assertEqual(adapter.set_calls, 0)


class DriverObservatieTest(unittest.TestCase):
    def test_read_only_observatie_bewaart_volledige_status(self):
        online = maak_actual(status_version=2)
        adapter = Mock()
        adapter.read_status.return_value = {
            "chargeLimit": 95,
            "soc": 91,
            "charging": True,
            "rangeKm": 234,
            "dataTimestamp": tijd(T0 + timedelta(minutes=1)),
        }
        actual, state = c10_goal.run_c10_driver(
            {"manual": {}}, online, adapter, "run-observe", T0 + timedelta(minutes=2)
        )
        self.assertEqual(state, "observed")
        self.assertEqual(actual["statusVersion"], 3)
        self.assertEqual(actual["sourceRunId"], "run-observe")
        self.assertEqual(actual["soc"], 91)
        self.assertEqual(actual["charging"], True)
        self.assertEqual(actual["rangeKm"], 234)
        self.assertNotIn("lastCommandId", actual)

    def test_observatie_rondt_een_eerdere_commando_fout_af(self):
        basis = maak_actual(status_version=2)
        desired = maak_desired(basis)
        online = maak_actual(
            status_version=3,
            command_id="manual-100",
            command_status="failed",
            data_timestamp=T0 + timedelta(seconds=30),
        )
        online["error"] = "RuntimeError"
        adapter = Mock()
        adapter.read_status.return_value = {
            "chargeLimit": 95,
            "soc": 91,
            "dataTimestamp": tijd(T0 + timedelta(minutes=1)),
        }
        actual, state = c10_goal.run_c10_driver(
            desired, online, adapter, "run-observe", T0 + timedelta(minutes=2)
        )
        self.assertEqual(state, "observed")
        self.assertEqual(actual["statusVersion"], 4)
        self.assertEqual(actual["completedDesiredVersion"], desired["desiredVersion"])
        self.assertEqual(actual["lastCommand"]["commandStatus"], "failed")
        self.assertEqual(actual["lastCommand"]["error"], "RuntimeError")
        self.assertEqual(actual["soc"], 91)
        self.assertNotIn("commandStatus", actual)
        self.assertNotIn("lastCommandId", actual)
        self.assertEqual(c10_goal.evaluate_command(desired, actual), "idle")
        self.assertEqual(c10_goal.select_goal(desired), 100)
        adapter.set_goal.assert_not_called()

    def test_al_bevestigd_doel_wordt_alleen_geobserveerd(self):
        basis = maak_actual(status_version=2)
        desired = maak_desired(basis)
        online = maak_actual(
            status_version=3,
            command_id="manual-100",
            command_status="confirmed",
            charge_limit=100,
            data_timestamp=T0 + timedelta(seconds=30),
            updated_at=T0 + timedelta(seconds=30),
        )
        adapter = Mock()
        adapter.read_status.return_value = {
            "chargeLimit": 100,
            "soc": 91,
            "dataTimestamp": tijd(T0 + timedelta(minutes=1)),
        }
        actual, state = c10_goal.run_c10_driver(
            desired, online, adapter, "run-observe", T0 + timedelta(minutes=2)
        )
        self.assertEqual(state, "observed")
        self.assertEqual(actual["completedDesiredVersion"], desired["desiredVersion"])
        self.assertEqual(actual["lastCommand"]["commandStatus"], "confirmed")
        self.assertNotIn("commandStatus", actual)
        self.assertEqual(c10_goal.evaluate_command(desired, actual), "idle")
        adapter.set_goal.assert_not_called()

    def test_nieuwe_desired_versie_na_afronding_mag_weer_reconcilieren(self):
        basis = maak_actual(status_version=2)
        desired = maak_desired(basis)
        online = maak_actual(
            status_version=3,
            command_id="manual-100",
            command_status="confirmed",
            charge_limit=100,
            data_timestamp=T0 + timedelta(seconds=30),
            updated_at=T0 + timedelta(seconds=30),
        )
        adapter = Mock()
        adapter.read_status.return_value = {
            "chargeLimit": 100,
            "soc": 91,
            "dataTimestamp": tijd(T0 + timedelta(minutes=1)),
        }
        actual, state = c10_goal.run_c10_driver(
            desired, online, adapter, "run-observe", T0 + timedelta(minutes=2)
        )
        self.assertEqual(state, "observed")
        nieuwer = c10_goal.new_desired(
            desired,
            actual,
            "manual-95",
            95,
            tijd(T0 + timedelta(minutes=3)),
        )
        self.assertEqual(nieuwer["desiredVersion"], desired["desiredVersion"] + 1)
        self.assertEqual(c10_goal.select_goal(nieuwer), 95)
        self.assertEqual(c10_goal.evaluate_command(nieuwer, actual), "pending")

    def test_onafhankelijke_bevestiging_voorkomt_een_commando(self):
        basis = maak_actual(status_version=2)
        desired = maak_desired(basis)
        online = maak_actual(
            status_version=3,
            command_id="ander",
            charge_limit=100,
            data_timestamp=T0 + timedelta(seconds=30),
        )
        adapter = Mock()
        adapter.read_status.return_value = {
            "chargeLimit": 100,
            "soc": 91,
            "dataTimestamp": tijd(T0 + timedelta(minutes=1)),
        }
        actual, state = c10_goal.run_c10_driver(
            desired, online, adapter, "run-observe", T0 + timedelta(minutes=2)
        )
        self.assertEqual(state, "observed")
        self.assertNotIn("lastCommandId", actual)
        self.assertEqual(c10_goal.evaluate_command(desired, actual), "confirmed")
        adapter.set_goal.assert_not_called()


class JsonOpslagTest(unittest.TestCase):
    def test_alleen_een_ontbrekend_bestand_krijgt_een_leege_default(self):
        with tempfile.TemporaryDirectory() as mapnaam:
            bestand = Path(mapnaam) / "state.json"
            self.assertEqual(c10_goal.load_json(bestand, {}), {})
            bestand.write_text("{ kapot", encoding="utf-8")
            with self.assertRaises(json.JSONDecodeError):
                c10_goal.load_json(bestand, {})
            self.assertEqual(bestand.read_text(encoding="utf-8"), "{ kapot")


class CliTest(unittest.TestCase):
    def test_fake_desired_en_run_werken_end_to_end(self):
        with tempfile.TemporaryDirectory() as mapnaam:
            desired_file = str(Path(mapnaam) / "desired.json")
            actual_file = str(Path(mapnaam) / "actual.json")
            with contextlib.redirect_stdout(io.StringIO()):
                resultaat = c10_goal.main([
                    "desired",
                    "--desired-file", desired_file,
                    "--actual-file", actual_file,
                    "--command-id", "manual-100",
                    "--goal-soc", "100",
                    "--requested-at", "2020-01-01T00:00:00Z",
                ])
                self.assertEqual(resultaat, 0)
                resultaat = c10_goal.main([
                    "run",
                    "--desired-file", desired_file,
                    "--actual-file", actual_file,
                    "--source-run-id", "fake-run",
                ])
            self.assertEqual(resultaat, 0)
            with open(desired_file, encoding="utf-8") as handle:
                desired = json.load(handle)
            with open(actual_file, encoding="utf-8") as handle:
                actual = json.load(handle)
            self.assertEqual(desired["desiredVersion"], 1)
            self.assertEqual(actual["lastCommandId"], "manual-100")
            self.assertEqual(actual["commandStatus"], "confirmed")
            self.assertEqual(actual["chargeLimit"], 100)
            self.assertEqual(actual["sourceRunId"], "fake-run")

    def test_run_zonder_desired_doel_geeft_een_fout(self):
        with tempfile.TemporaryDirectory() as mapnaam:
            actual_file = Path(mapnaam) / "actual.json"
            with contextlib.redirect_stderr(io.StringIO()):
                resultaat = c10_goal.main([
                    "run",
                    "--desired-file", str(Path(mapnaam) / "ontbreekt.json"),
                    "--actual-file", str(actual_file),
                    "--source-run-id", "fake-run",
                ])
            self.assertEqual(resultaat, 1)
            self.assertFalse(actual_file.exists())

    def test_failed_cli_publiceert_de_fout_en_geeft_exit_1(self):
        with tempfile.TemporaryDirectory() as mapnaam:
            desired_file = str(Path(mapnaam) / "desired.json")
            actual_file = str(Path(mapnaam) / "actual.json")
            with contextlib.redirect_stdout(io.StringIO()):
                c10_goal.main([
                    "desired",
                    "--desired-file", desired_file,
                    "--actual-file", actual_file,
                    "--command-id", "manual-100",
                    "--goal-soc", "100",
                    "--requested-at", "2020-01-01T00:00:00Z",
                ])
                with patch.dict(c10_goal.os.environ, {"FAKE_NO_CHANGE": "1"}):
                    resultaat = c10_goal.main([
                        "run",
                        "--desired-file", desired_file,
                        "--actual-file", actual_file,
                        "--source-run-id", "fake-run",
                    ])
            self.assertEqual(resultaat, 1)
            with open(actual_file, encoding="utf-8") as handle:
                actual = json.load(handle)
            self.assertEqual(actual["commandStatus"], "failed")
            self.assertEqual(actual["error"], "goal not confirmed")


if __name__ == "__main__":
    unittest.main()
