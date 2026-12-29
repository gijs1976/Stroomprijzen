import argparse
import copy
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import c10_driver
import c10_goal


T0 = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)


class FakeRemote:
    def __init__(self, data):
        self.data = copy.deepcopy(data)
        self.fetch_calls = 0
        self.on_fetch = None

    def fetch(self):
        self.fetch_calls += 1
        if self.on_fetch:
            self.on_fetch(self.fetch_calls)

    def read(self, path, default=None):
        return copy.deepcopy(self.data.get(path, default))


class GoalAdapter:
    def __init__(self):
        self.charge_limit = 95
        self.read_calls = 0
        self.set_calls = 0

    def read_status(self):
        self.read_calls += 1
        return {
            "chargeLimit": self.charge_limit,
            "soc": 90,
            "dataTimestamp": (T0 + timedelta(minutes=1)).isoformat(),
        }

    def set_goal(self, goal, command_id):
        self.set_calls += 1
        self.charge_limit = goal


def args():
    return argparse.Namespace(
        desired_file="desired/c10.json",
        actual_file="actual/c10.json",
        source_run_id="run-1",
    )

def online(status_version=2):
    return {
        "car": "c10",
        "statusVersion": status_version,
        "sourceRunId": "old-run",
        "chargeLimit": 95,
        "soc": 90,
        "dataTimestamp": (T0 - timedelta(minutes=1)).isoformat(),
        "updatedAt": (T0 - timedelta(minutes=1)).isoformat(),
    }


def desired(actual):
    return c10_goal.new_desired(
        {},
        actual,
        "manual-100",
        100,
        T0.isoformat(),
    )


class RemoteStateTest(unittest.TestCase):
    def test_alleen_een_echt_ontbrekend_bestand_krijgt_een_default(self):
        remote = c10_driver.RemoteState()
        with patch.object(
            c10_driver.subprocess,
            "run",
            return_value=Mock(stdout="", returncode=0),
        ) as run:
            self.assertEqual(remote.read("actual/c10.json", {}), {})
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.args[0][:2], ["git", "ls-tree"])

    def test_bestaande_json_wordt_gelezen(self):
        remote = c10_driver.RemoteState()
        with patch.object(
            c10_driver.subprocess,
            "run",
            side_effect=[
                Mock(stdout="actual/c10.json\n", returncode=0),
                Mock(stdout='{"statusVersion": 3}', returncode=0),
            ],
        ):
            self.assertEqual(remote.read("actual/c10.json", {}), {"statusVersion": 3})

    def test_git_fout_wordt_niet_als_ontbrekend_bestand_gelezen(self):
        remote = c10_driver.RemoteState()
        with patch.object(
            c10_driver.subprocess,
            "run",
            side_effect=subprocess.CalledProcessError(1, "git"),
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                remote.read("actual/c10.json", {})


class RemoteGuardTest(unittest.TestCase):
    def test_guard_vergelijkt_de_remote_versie_en_command_id(self):
        requested = desired(online())
        remote = FakeRemote({"desired/c10.json": requested})
        guard = c10_driver.RemoteDesiredGuard(remote, "desired/c10.json", requested)
        self.assertTrue(guard("manual-100"))
        remote.data["desired/c10.json"]["desiredVersion"] = 2
        self.assertFalse(guard("manual-100"))
        self.assertEqual(remote.fetch_calls, 2)

    def test_guard_faalt_dicht_bij_leesfout(self):
        requested = desired(online())
        remote = Mock()
        remote.read.side_effect = ValueError("kapot")
        guard = c10_driver.RemoteDesiredGuard(remote, "desired/c10.json", requested)
        self.assertFalse(guard("manual-100"))


class WorkflowTest(unittest.TestCase):
    def lees(self, naam):
        root = Path(__file__).resolve().parent.parent
        return (root / ".github" / "workflows" / naam).read_text(encoding="utf-8")

    def test_driver_is_real_geserialiseerd_en_gebruikt_een_externe_cache(self):
        workflow = self.lees("c10-driver.yml")
        self.assertIn("group: c10-driver", workflow)
        self.assertIn("pip install leapmotor-api==0.6.0", workflow)
        self.assertIn("sha256sum -c", workflow)
        self.assertIn("path: /tmp/stroomprijzen-c10-session", workflow)
        self.assertIn("python scripts/c10_driver.py", workflow)
        self.assertNotIn("python scripts/c10_driver.py --fake", workflow)
        self.assertIn("git config user.name", workflow)

    def test_desired_wordt_voor_dispatch_gecommit(self):
        workflow = self.lees("c10-desired.yml")
        desired = workflow.index("args=(desired")
        publiceer = workflow.index("- name: Publiceer desired")
        dispatch = workflow.index("- name: Start C10-driver")
        self.assertLess(desired, publiceer)
        self.assertLess(publiceer, dispatch)
        self.assertIn("python scripts/c10_goal.py \"${args[@]}\"", workflow)
        self.assertIn("git commit -m \"C10 desired update\"", workflow)
        self.assertIn("online=$(git show origin/main:desired/c10.json", workflow)
        self.assertIn("if [ \"$online\" != \"$basis\" ]", workflow)
        self.assertIn("gh workflow run c10-driver.yml", workflow)

    def test_desired_geeft_alleen_velden_voor_de_gekozen_actie_door(self):
        workflow = self.lees("c10-desired.yml")
        self.assertEqual(workflow.count('default: "0"'), 3)
        self.assertIn('case "$ACTION" in', workflow)
        self.assertIn('set-goal) args+=(--goal-soc "$GOAL_SOC") ;;', workflow)
        self.assertIn(
            'cap-limit) args+=(--cap-soc "$CAP_SOC" --base-charge-limit "$BASE_CHARGE_LIMIT") ;;',
            workflow,
        )
        self.assertNotIn('if [ -n "$GOAL_SOC" ]', workflow)
        self.assertNotIn('if [ -n "$CAP_SOC" ]', workflow)

    def test_oude_c10_workflows_zijn_verdwenen(self):
        root = Path(__file__).resolve().parent.parent / ".github" / "workflows"
        self.assertFalse((root / "leapmotor-status.yml").exists())
        self.assertFalse((root / "leapmotor-command.yml").exists())

    def test_legacy_slim_en_tesla_status_doen_alleen_nog_tesla(self):
        workflow = self.lees("slim-charging.yml")
        self.assertNotIn("leapmotor", workflow.lower())
        self.assertNotIn("leap-status.json", workflow)
        self.assertNotIn("c10-driver.yml", workflow)
        script = (Path(__file__).resolve().parent.parent / "scripts" / "slim_charging.py").read_text(encoding="utf-8")
        self.assertIn('LEGACY_CARS = ("tesla",)', script)
        tesla = self.lees("tesla-status.yml")
        self.assertIn(".slim.tesla // false", tesla)
        self.assertNotIn("[.slim.leap", tesla)
        instellingen = self.lees("slim-instellingen.yml")
        self.assertIn("gh workflow run c10-driver.yml", instellingen)
        self.assertIn(".slim.tesla // false", instellingen)

    def test_cache_save_en_volledige_login_zijn_expliciet(self):
        workflow = self.lees("c10-driver.yml")
        self.assertIn("steps.driver.outputs.cache-save", workflow)
        self.assertIn("C10_FORCE_LOGIN", workflow)
        self.assertIn("forceLogin", workflow)

    def test_exacte_cachekey_valideert_en_mag_nooit_stil_een_login_starten(self):
        workflow = self.lees("c10-driver.yml")
        self.assertIn("cacheKey:", workflow)
        self.assertIn("c10-session-*) ;;", workflow)
        self.assertIn("inputs.cacheKey || format(", workflow)
        self.assertIn("inputs.cacheKey == '' && 'c10-session-' || ''", workflow)
        self.assertNotIn(" ? ", workflow)
        self.assertIn("fail-on-cache-miss: \"${{ inputs.cacheKey != '' }}\"", workflow)
        self.assertIn("path: /tmp/stroomprijzen-c10-session", workflow)
        self.assertNotIn("stroomrijzen", workflow)

    def test_read_only_is_een_expliciete_workflowinput(self):
        workflow = self.lees("c10-driver.yml")
        self.assertIn("readOnly:", workflow)
        self.assertIn("C10_READ_ONLY: ${{ inputs.readOnly }}", workflow)
        self.assertIn('default: false', workflow)


class ActualPublisherTest(unittest.TestCase):
    def test_ongewijzigde_actual_wordt_niet_gecommit(self):
        publisher = c10_driver.ActualPublisher("actual/c10.json")
        publisher._git = Mock(return_value=Mock(stdout="", returncode=0))
        with patch.object(c10_driver, "write_json") as schrijf:
            self.assertFalse(publisher.publish({"statusVersion": 1}))
        schrijf.assert_called_once()
        publisher._git.assert_called_once_with("status", "--porcelain", "--", "actual/c10.json")

    def test_push_met_rebase_en_daarna_succes(self):
        publisher = c10_driver.ActualPublisher("actual/c10.json")
        push_calls = 0

        def git(*args, check=True):
            if args[0] == "status":
                return Mock(stdout=" M actual/c10.json", returncode=0)
            if args[0] == "push":
                nonlocal push_calls
                push_calls += 1
                return Mock(returncode=1 if push_calls == 1 else 0)
            return Mock(returncode=0, stdout="")

        publisher._git = Mock(side_effect=git)
        with patch.object(c10_driver, "write_json"):
            self.assertTrue(publisher.publish({"statusVersion": 1}))
        self.assertEqual(push_calls, 2)
        git_commando_regels = [aanroep.args for aanroep in publisher._git.call_args_list]
        self.assertIn(("rebase", "origin/main"), git_commando_regels)


class DesiredPublisherTest(unittest.TestCase):
    def test_een_al_gewijzigde_remote_desired_wordt_niet_overschreven(self):
        publisher = c10_driver.DesiredPublisher("desired/c10.json")
        publisher._git = Mock(side_effect=[
            Mock(returncode=0, stdout=""),
            Mock(returncode=0, stdout='{"desiredVersion": 2}'),
        ])
        with patch.object(c10_driver, "write_json") as schrijf:
            with self.assertRaisesRegex(RuntimeError, "tussentijds gewijzigd"):
                publisher.publish({"desiredVersion": 2})
        schrijf.assert_not_called()

    def test_pushrace_met_een_andere_desired_stopt_vóór_rebase(self):
        publisher = c10_driver.DesiredPublisher("desired/c10.json")
        calls = []
        show_calls = 0

        def git(*args, check=True):
            nonlocal show_calls
            calls.append(args)
            if args[0] == "show":
                show_calls += 1
                version = 1 if show_calls == 1 else 2
                return Mock(returncode=0, stdout=f'{{"desiredVersion": {version}}}')
            if args[0] == "status":
                return Mock(returncode=0, stdout=" M desired/c10.json")
            if args[0] == "push":
                return Mock(returncode=1, stdout="")
            return Mock(returncode=0, stdout="")

        publisher._git = Mock(side_effect=git)
        with patch.object(c10_driver, "write_json"):
            with self.assertRaisesRegex(RuntimeError, "tussentijds gewijzigd"):
                publisher.publish({"desiredVersion": 2})
        self.assertNotIn(("rebase", "origin/main"), calls)

    def test_een_botupdate_aan_een_ander_bestand_mag_wel_rebasen(self):
        publisher = c10_driver.DesiredPublisher("desired/c10.json")
        calls = []
        push_calls = 0

        def git(*args, check=True):
            nonlocal push_calls
            calls.append(args)
            if args[0] == "show":
                return Mock(returncode=0, stdout='{"desiredVersion": 1}')
            if args[0] == "status":
                return Mock(returncode=0, stdout=" M desired/c10.json")
            if args[0] == "push":
                push_calls += 1
                return Mock(returncode=1 if push_calls == 1 else 0, stdout="")
            return Mock(returncode=0, stdout="")

        publisher._git = Mock(side_effect=git)
        with patch.object(c10_driver, "write_json"):
            self.assertTrue(publisher.publish({"desiredVersion": 2}))
        self.assertEqual(push_calls, 2)
        self.assertIn(("rebase", "origin/main"), calls)


class DriverTest(unittest.TestCase):
    def test_read_only_run_publiceert_een_nieuwere_observatie(self):
        remote = FakeRemote({
            "desired/c10.json": {
                "target": {"goalSoc": 97},
                "manual": {},
                "slim": {"enabled": True},
            },
            "actual/c10.json": online(),
        })
        adapter = Mock()
        adapter.read_status.return_value = {
            "chargeLimit": 95,
            "soc": 91,
            "charging": False,
            "dataTimestamp": (T0 + timedelta(minutes=1)).isoformat(),
        }
        publisher = Mock()
        actual, state = c10_driver.run_driver(
            args(), remote, adapter, T0 + timedelta(minutes=2), publisher
        )
        self.assertEqual(state, "observed")
        self.assertEqual(actual["statusVersion"], 3)
        self.assertEqual(actual["soc"], 91)
        publisher.publish.assert_called_once_with(actual)
        adapter.configureer_doel.assert_called_once_with(97, True)

    def test_legacy_slim_toggle_overrulet_de_geinitialiseerde_desired_waarde(self):
        remote = FakeRemote({
            "desired/c10.json": {
                "target": {"goalSoc": 97},
                "manual": {},
                "slim": {"enabled": True},
            },
            "actual/c10.json": online(),
            "slim-state.json": {"slim": {"leap": False}},
        })
        adapter = Mock()
        adapter.read_status.return_value = {
            "chargeLimit": 94,
            "rawChargeLimit": 94,
            "soc": 95,
            "dataTimestamp": (T0 + timedelta(minutes=1)).isoformat(),
        }
        c10_driver.run_driver(
            args(), remote, adapter, T0 + timedelta(minutes=2), Mock()
        )
        adapter.configureer_doel.assert_called_once_with(97, False)

    def test_goal_run_gebruikt_de_remote_guard_en_bevestigt(self):
        actual = online()
        requested = desired(actual)
        remote = FakeRemote({
            "desired/c10.json": requested,
            "actual/c10.json": actual,
        })
        adapter = GoalAdapter()
        publisher = Mock()
        published, state = c10_driver.run_driver(
            args(), remote, adapter, T0 + timedelta(minutes=2), publisher
        )
        self.assertEqual(state, "confirmed")
        self.assertEqual(published["commandStatus"], "confirmed")
        self.assertEqual(published["chargeLimit"], 100)
        self.assertEqual(adapter.set_calls, 1)
        self.assertEqual(remote.fetch_calls, 3)
        self.assertEqual(publisher.publish.call_count, 2)
        self.assertEqual(publisher.publish.call_args_list[0].args[0]["commandStatus"], "running")
        self.assertEqual(publisher.publish.call_args_list[1].args[0], published)

    def test_read_only_laat_een_openstaand_commando_onberoerd(self):
        basis = online()
        requested = desired(basis)
        remote = FakeRemote({
            "desired/c10.json": requested,
            "actual/c10.json": basis,
        })
        adapter = Mock()
        decider = Mock()
        actual, state = c10_driver.run_driver(
            args(), remote, adapter, T0 + timedelta(minutes=2), Mock(),
            slim_decider=decider, read_only=True,
        )
        self.assertEqual(state, "pending")
        self.assertEqual(actual, basis)
        adapter.read_status.assert_not_called()
        adapter.execute_command.assert_not_called()
        decider.assert_not_called()

    def test_remote_wijziging_na_set_blokkeert_definitieve_publicatie(self):
        actual = online()
        requested = desired(actual)
        remote = FakeRemote({
            "desired/c10.json": requested,
            "actual/c10.json": actual,
        })

        def wijzig_bij_derde_fetch(fetch_calls):
            if fetch_calls == 3:
                remote.data["desired/c10.json"] = c10_goal.new_desired(
                    requested,
                    actual,
                    "manual-95",
                    95,
                    (T0 + timedelta(seconds=1)).isoformat(),
                )

        remote.on_fetch = wijzig_bij_derde_fetch
        adapter = GoalAdapter()
        publisher = Mock()
        published, state = c10_driver.run_driver(
            args(), remote, adapter, T0 + timedelta(minutes=2), publisher
        )
        self.assertEqual(state, "stale")
        self.assertEqual(published["commandStatus"], "running")
        self.assertEqual(adapter.set_calls, 1)
        self.assertEqual(publisher.publish.call_count, 2)
        for aanroep in publisher.publish.call_args_list:
            self.assertEqual(aanroep.args[0]["commandStatus"], "running")

    def test_mislukte_running_publicatie_blokkeert_het_commando(self):
        actual = online()
        requested = desired(actual)
        remote = FakeRemote({
            "desired/c10.json": requested,
            "actual/c10.json": actual,
        })
        adapter = GoalAdapter()
        publisher = Mock()
        publisher.publish.side_effect = RuntimeError("push mislukt")
        with self.assertRaisesRegex(RuntimeError, "push mislukt"):
            c10_driver.run_driver(
                args(), remote, adapter, T0 + timedelta(minutes=2), publisher
            )
        self.assertEqual(adapter.set_calls, 0)
        self.assertEqual(publisher.publish.call_count, 1)

    def test_ontbrekende_credentials_zijn_een_duidelijke_fout(self):
        with patch.dict(os.environ, {"LEAPMOTOR_USERNAME": "", "LEAPMOTOR_PASSWORD": ""}):
            with self.assertRaisesRegex(RuntimeError, "LEAPMOTOR_USERNAME"):
                c10_driver.build_real_adapter()


class SlimAdapter:
    def __init__(self, events):
        self.events = events
        self.charge_limit = 97
        self.charging = False
        self.asleep = False
        self.commands = []

    def read_status(self):
        self.events.append(("read", self.charge_limit))
        timestamp = (T0 + timedelta(minutes=3)).isoformat()
        return {
            "chargeLimit": self.charge_limit,
            "rawChargeLimit": self.charge_limit,
            "soc": 95,
            "charging": self.charging,
            "asleep": self.asleep,
            "dataTimestamp": timestamp,
            "updatedAt": timestamp,
        }

    def execute_command(self, manual, measurement):
        del measurement
        self.events.append(("command", manual["action"]))
        self.commands.append(copy.deepcopy(manual))
        if manual["action"] == "cap-limit":
            self.charge_limit = manual["capSoc"]
        elif manual["action"] == "charging-start":
            self.charging = True
        elif manual["action"] == "charging-stop":
            self.charging = False
        elif manual["action"] == "wake":
            self.asleep = False
        return self.read_status()


class SlimDriverTest(unittest.TestCase):
    def remote(self):
        return FakeRemote({
            "desired/c10.json": {
                "desiredVersion": 1,
                "target": {"goalSoc": 97},
                "manual": {},
                "slim": {"enabled": True},
            },
            "actual/c10.json": online(),
            "slim-state.json": {"slim": {"leap": True}},
        })

    def decider(self, desired, slim_state, actual, now):
        del desired, slim_state, now
        self.assertEqual(actual["rawChargeLimit"], 97)
        return {
            "presentation": {"enabled": True, "laadblokken": {"uren": [123], "melding": "", "nodig": 1}},
            "command": {
                "action": "cap-limit",
                "source": "slim",
                "capSoc": 94,
                "baseChargeLimit": 97,
            },
        }

    def test_observatie_en_desired_worden_vóór_het_commando_gepubliceerd(self):
        events = []
        remote = self.remote()
        adapter = SlimAdapter(events)
        publisher = Mock()
        publisher.publish.side_effect = lambda actual: events.append(
            ("actual", actual["statusVersion"], actual.get("commandStatus"))
        )
        desired_publisher = Mock()

        def publish_desired(requested):
            events.append(("desired", requested["manual"]["action"]))
            remote.data["desired/c10.json"] = copy.deepcopy(requested)

        desired_publisher.publish.side_effect = publish_desired
        actual, state = c10_driver.run_driver(
            args(), remote, adapter, T0 + timedelta(minutes=2), publisher,
            desired_publisher=desired_publisher, slim_decider=self.decider,
        )
        self.assertEqual(state, "confirmed")
        self.assertEqual(actual["rawChargeLimit"], 94)
        self.assertEqual(actual["commandAction"], "cap-limit")
        self.assertEqual(actual["slimDecision"]["commandStatus"], "confirmed")
        self.assertEqual(adapter.commands[0]["action"], "cap-limit")
        self.assertLess(events.index(("desired", "cap-limit")), events.index(("command", "cap-limit")))
        self.assertEqual(events[0], ("read", 97))
        self.assertIn(("actual", 3, None), events)
        self.assertLess(events.index(("actual", 3, None)), events.index(("desired", "cap-limit")))

    def test_observatie_rondt_een_slim_stop_met_historiek_af(self):
        requested = {
            "car": "c10",
            "desiredVersion": 3,
            "target": {"goalSoc": 97},
            "manual": {
                "commandId": "slim-stop",
                "requestedAt": T0.isoformat(),
                "source": "slim",
                "baseStatusVersion": 14,
                "action": "charging-stop",
            },
            "slim": {"enabled": True},
        }
        basis = online(status_version=16)
        basis.update({
            "chargeLimit": 97,
            "rawChargeLimit": 95,
            "soc": 96,
            "charging": False,
            "completedDesiredVersion": 2,
            "lastCommandId": "slim-stop",
            "commandStatus": "confirmed",
            "commandAction": "charging-stop",
            "dataTimestamp": (T0 + timedelta(minutes=1)).isoformat(),
            "updatedAt": (T0 + timedelta(minutes=1)).isoformat(),
            "slimDecision": {
                "enabled": True,
                "appLaden": False,
                "laatsteSlimStop": None,
                "laatsteSlimStopSoc": None,
            },
        })
        remote = FakeRemote({
            "desired/c10.json": requested,
            "actual/c10.json": basis,
            "slim-state.json": {"slim": {"leap": True}},
        })
        adapter = Mock()
        adapter.read_status.return_value = {
            "chargeLimit": 97,
            "rawChargeLimit": 95,
            "soc": 96,
            "charging": False,
            "asleep": False,
            "dataTimestamp": (T0 + timedelta(minutes=3)).isoformat(),
            "updatedAt": (T0 + timedelta(minutes=3)).isoformat(),
        }
        decider = Mock()
        actual, state = c10_driver.run_driver(
            args(), remote, adapter, T0 + timedelta(minutes=2), Mock(),
            slim_decider=decider, read_only=True,
        )
        self.assertEqual(state, "observed")
        decider.assert_not_called()
        self.assertEqual(actual["completedDesiredVersion"], 3)
        self.assertEqual(actual["lastCommand"]["commandId"], "slim-stop")
        self.assertEqual(actual["slimDecision"]["laatsteSlimStop"], basis["updatedAt"])
        self.assertEqual(actual["slimDecision"]["laatsteSlimStopSoc"], 96)

    def test_handmatige_laadacties_werken_de_slimsessie_bij(self):
        for action, charging, verwacht in (
            ("charging-start", False, True),
            ("charging-stop", True, False),
        ):
            with self.subTest(action=action):
                remote = self.remote()
                basis = online()
                basis.update({
                    "charging": charging,
                    "slimDecision": {"enabled": True, "appLaden": not verwacht},
                })
                requested = c10_goal.new_desired(
                    remote.data["desired/c10.json"],
                    basis,
                    f"manual-{action}",
                    None,
                    T0.isoformat(),
                    action=action,
                    source="manual",
                )
                remote.data["desired/c10.json"] = requested
                remote.data["actual/c10.json"] = basis
                adapter = SlimAdapter([])
                adapter.charging = charging
                decider = Mock()
                actual, state = c10_driver.run_driver(
                    args(), remote, adapter, T0 + timedelta(minutes=2), Mock(),
                    slim_decider=decider,
                )
                self.assertEqual(state, "confirmed")
                self.assertEqual(actual["slimDecision"]["appLaden"], verwacht)
                decider.assert_not_called()

    def test_mislukte_desired_publicatie_blokkeert_het_auto_commando(self):
        events = []
        remote = self.remote()
        adapter = SlimAdapter(events)
        desired_publisher = Mock()
        desired_publisher.publish.side_effect = RuntimeError("desired push mislukt")
        with self.assertRaisesRegex(RuntimeError, "desired push mislukt"):
            c10_driver.run_driver(
                args(), remote, adapter, T0 + timedelta(minutes=2), Mock(),
                desired_publisher=desired_publisher, slim_decider=self.decider,
            )
        self.assertEqual(adapter.commands, [])

    def test_observatie_na_een_failed_cap_maakt_opnieuw_slim_beslissen_mogelijk(self):
        basis = online()
        basis.update({"chargeLimit": 97, "rawChargeLimit": 97, "soc": 95})
        requested = c10_goal.new_desired(
            {}, basis, "cap-1", None, T0.isoformat(),
            action="cap-limit", cap_soc=94, base_charge_limit=97, source="slim",
        )
        failed = {
            **basis,
            "statusVersion": 3,
            "lastCommandId": "cap-1",
            "commandStatus": "failed",
            "commandAction": "cap-limit",
            "error": "cap stale",
            "dataTimestamp": (T0 + timedelta(seconds=1)).isoformat(),
            "updatedAt": (T0 + timedelta(seconds=1)).isoformat(),
        }
        remote = FakeRemote({
            "desired/c10.json": requested,
            "actual/c10.json": failed,
            "slim-state.json": {"slim": {"leap": True}},
        })
        adapter = SlimAdapter([])
        publisher = Mock()
        desired_publisher = Mock()
        decider = Mock(return_value={
            "presentation": {"enabled": True, "laadblokken": {"uren": []}},
            "command": None,
        })
        actual, state = c10_driver.run_driver(
            args(), remote, adapter, T0 + timedelta(minutes=2), publisher,
            desired_publisher=desired_publisher, slim_decider=decider,
        )
        self.assertEqual(state, "observed")
        self.assertEqual(actual["completedDesiredVersion"], requested["desiredVersion"])
        self.assertEqual(c10_goal.evaluate_command(requested, actual), "idle")
        decider.assert_called_once()
        desired_publisher.publish.assert_not_called()

    def test_een_mislukt_stop_herstelt_de_vorige_app_laden_en_stop_historiek(self):
        remote = self.remote()
        vorige = {
            "enabled": True,
            "appLaden": True,
            "updatedAt": "oud",
            "laatsteSlimStop": "stop-eerder",
            "laatsteSlimStopSoc": 90,
        }
        remote.data["actual/c10.json"]["slimDecision"] = vorige
        adapter = SlimAdapter([])
        adapter.charging = True
        readback = {
            "chargeLimit": 97,
            "rawChargeLimit": 97,
            "soc": 95,
            "charging": True,
            "asleep": False,
            "dataTimestamp": (T0 + timedelta(minutes=3)).isoformat(),
            "updatedAt": (T0 + timedelta(minutes=3)).isoformat(),
        }
        now = T0 + timedelta(minutes=2)

        def decider(desired, slim_state, actual, moment):
            del desired, slim_state, actual, moment
            return {
                "presentation": {
                    "enabled": True,
                    "updatedAt": now.isoformat(),
                    "appLaden": False,
                    "laatsteSlimStop": now.isoformat(),
                    "laatsteSlimStopSoc": 95,
                    "laadblokken": {"uren": []},
                },
                "command": {"action": "charging-stop", "source": "slim"},
            }

        desired_publisher = Mock()
        desired_publisher.publish.side_effect = lambda requested: remote.data.__setitem__(
            "desired/c10.json", copy.deepcopy(requested)
        )
        with patch.object(SlimAdapter, "execute_command", return_value=readback):
            actual, state = c10_driver.run_driver(
                args(), remote, adapter, now, Mock(),
                desired_publisher=desired_publisher, slim_decider=decider,
            )
        self.assertEqual(state, "failed")
        self.assertEqual(actual["slimDecision"]["commandStatus"], "failed")
        self.assertTrue(actual["slimDecision"]["appLaden"])
        self.assertEqual(actual["slimDecision"]["laatsteSlimStop"], "stop-eerder")
        self.assertEqual(actual["slimDecision"]["laatsteSlimStopSoc"], 90)

    def test_de_eerdere_slim_decision_is_beschikbaar_voor_de_volgende_beslissing(self):
        remote = self.remote()
        vorige = {"enabled": True, "appLaden": True, "updatedAt": "oud"}
        remote.data["actual/c10.json"]["slimDecision"] = vorige
        adapter = SlimAdapter([])
        gezien = []

        def decider(desired, slim_state, actual, now):
            del desired, slim_state, now
            gezien.append(copy.deepcopy(actual["slimDecision"]))
            return {
                "presentation": {"enabled": True, "appLaden": True, "laadblokken": {"uren": []}},
                "command": None,
            }

        actual, state = c10_driver.run_driver(
            args(), remote, adapter, T0 + timedelta(minutes=2), Mock(),
            desired_publisher=Mock(), slim_decider=decider,
        )
        self.assertEqual(state, "observed")
        self.assertEqual(gezien, [vorige])
        self.assertEqual(actual["slimDecision"]["appLaden"], True)
        self.assertNotEqual(actual["slimDecision"], vorige)

    def test_een_slimfout_behoudt_de_laatste_geldige_beslissing_en_zijn_tijd(self):
        remote = self.remote()
        vorige = {
            "enabled": True,
            "appLaden": True,
            "updatedAt": "oud",
            "laadblokken": {"uren": [123], "melding": "", "nodig": 1},
            "laatsteSlimStop": "stop-eerder",
        }
        remote.data["actual/c10.json"]["slimDecision"] = vorige
        adapter = SlimAdapter([])
        decider = Mock(side_effect=ValueError("geheim-detail"))
        desired_publisher = Mock()
        now = T0 + timedelta(minutes=2)
        actual, state = c10_driver.run_driver(
            args(), remote, adapter, now, Mock(),
            desired_publisher=desired_publisher, slim_decider=decider,
        )
        self.assertEqual(state, "observed")
        self.assertEqual(actual["slimDecision"]["updatedAt"], "oud")
        self.assertEqual(actual["slimDecision"]["errorUpdatedAt"], now.isoformat())
        self.assertEqual(actual["slimDecision"]["error"], "ValueError")
        self.assertEqual(actual["slimDecision"]["laadblokken"], vorige["laadblokken"])
        self.assertEqual(actual["slimDecision"]["laatsteSlimStop"], "stop-eerder")
        self.assertNotIn("geheim-detail", str(actual))
        desired_publisher.publish.assert_not_called()

    def test_zonder_actie_wordt_alleen_de_beslissing_gepubliceerd(self):
        remote = self.remote()
        adapter = SlimAdapter([])
        desired_publisher = Mock()
        publisher = Mock()

        def geen_actie(desired, slim_state, actual, now):
            del desired, slim_state, actual, now
            return {"presentation": {"enabled": False, "laadblokken": {"uren": []}}, "command": None}

        actual, state = c10_driver.run_driver(
            args(), remote, adapter, T0 + timedelta(minutes=2), publisher,
            desired_publisher=desired_publisher, slim_decider=geen_actie,
        )
        self.assertEqual(state, "observed")
        self.assertFalse(actual["slimDecision"]["enabled"])
        desired_publisher.publish.assert_not_called()
        self.assertEqual(adapter.commands, [])


class MainTest(unittest.TestCase):
    def draai_met_state(self, state):
        adapter = Mock()
        adapter.auth_summary.return_value = {}
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / "github-output"
            output.touch()
            with (
                patch.object(c10_driver, "build_real_adapter", return_value=adapter),
                patch.object(c10_driver.RemoteState, "fetch"),
                patch.object(
                    c10_driver,
                    "run_driver",
                    return_value=({"statusVersion": 1}, state),
                ),
                patch.dict(os.environ, {"GITHUB_OUTPUT": str(output)}),
            ):
                resultaat = c10_driver.main([])
            return resultaat, adapter, output.read_text(encoding="utf-8")

    def test_read_only_wordt_aan_de_driver_doorgegeven(self):
        adapter = Mock()
        adapter.auth_summary.return_value = {}
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / "github-output"
            output.touch()
            with (
                patch.object(c10_driver, "build_real_adapter", return_value=adapter),
                patch.object(c10_driver.RemoteState, "fetch"),
                patch.object(
                    c10_driver,
                    "run_driver",
                    return_value=({"statusVersion": 1}, "observed"),
                ) as run,
                patch.dict(os.environ, {
                    "GITHUB_OUTPUT": str(output),
                    "C10_READ_ONLY": "true",
                }),
            ):
                c10_driver.main([])
        self.assertTrue(run.call_args.kwargs["read_only"])

    def test_failed_en_stale_slaan_de_sessie_niet_op(self):
        for state in ("failed", "stale"):
            with self.subTest(state=state):
                resultaat, adapter, output = self.draai_met_state(state)
                self.assertEqual(resultaat, 1 if state == "failed" else 2)
                adapter.close.assert_called_once_with(save=False)
                self.assertEqual(output, "")

    def test_een_afgeronde_observatie_slaat_de_sessie_wel_op(self):
        resultaat, adapter, output = self.draai_met_state("observed")
        self.assertEqual(resultaat, 0)
        adapter.close.assert_called_once_with(save=True)
        self.assertEqual(output, "cache-save=true\n")


if __name__ == "__main__":
    unittest.main()
