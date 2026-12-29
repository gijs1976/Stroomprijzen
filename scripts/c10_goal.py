import argparse
import copy
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

RUNNING_TIMEOUT_SECONDS = 900
COMMAND_ACTIONS = {"set-goal", "wake", "charging-start", "charging-stop", "cap-limit"}
COMMAND_TIMEOUTS = {
    "set-goal": 30,
    "wake": 30,
    "charging-start": 30,
    "charging-stop": 360,
    "cap-limit": 30,
}


class StaleUpdate(ValueError):
    pass


def parse_time(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return copy.deepcopy(default)


def write_json(path, data):
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=destination.parent,
        prefix=destination.name + ".",
        delete=False,
    ) as handle:
        temporary = handle.name
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(temporary, destination)


def new_desired(
    current,
    actual,
    command_id,
    goal_soc,
    requested_at,
    *,
    action="set-goal",
    cap_soc=None,
    base_charge_limit=None,
    source="manual",
):
    current = current or {}
    command_id = (command_id or "").strip()
    if not command_id:
        raise ValueError("commandId ontbreekt")
    if action not in COMMAND_ACTIONS:
        raise ValueError(f"Onbekende C10-actie: {action}")
    if source not in ("manual", "slim"):
        raise ValueError("source moet manual of slim zijn")
    requested = parse_time(requested_at)
    if requested is None:
        raise ValueError("requestedAt is geen geldige ISO-tijd")

    def geldig_soc(waarde):
        return not isinstance(waarde, bool) and isinstance(waarde, int) and 50 <= waarde <= 100

    if action == "set-goal":
        if not geldig_soc(goal_soc):
            raise ValueError("goalSoc moet een integer van 50 t/m 100 zijn")
        if cap_soc is not None or base_charge_limit is not None:
            raise ValueError("cap-velden horen niet bij set-goal")
    else:
        if goal_soc is not None:
            raise ValueError("goalSoc hoort alleen bij set-goal")
    if action == "cap-limit":
        if not geldig_soc(cap_soc):
            raise ValueError("capSoc moet een integer van 50 t/m 100 zijn")
        if base_charge_limit is not None and not geldig_soc(base_charge_limit):
            raise ValueError("baseChargeLimit moet een integer van 50 t/m 100 zijn")
    elif cap_soc is not None or base_charge_limit is not None:
        raise ValueError("cap-velden horen alleen bij cap-limit")

    manual = {
        "commandId": command_id,
        "requestedAt": requested.isoformat(),
        "source": source,
        "baseStatusVersion": int((actual or {}).get("statusVersion") or 0),
    }
    if action == "set-goal":
        manual["goalSoc"] = goal_soc
    else:
        manual["action"] = action
    if action == "cap-limit":
        manual["capSoc"] = cap_soc
        if base_charge_limit is not None:
            manual["baseChargeLimit"] = base_charge_limit

    previous_manual = current.get("manual") or {}
    previous_time = parse_time(previous_manual.get("requestedAt"))
    if previous_manual.get("commandId") == command_id:
        if previous_time == requested and previous_manual == manual:
            return copy.deepcopy(current)
        raise ValueError("commandId is al voor een ander desired-commando gebruikt")
    if previous_time and requested < previous_time:
        raise StaleUpdate("oudere desired update geweigerd")
    target = copy.deepcopy(current.get("target") or {})
    if action == "set-goal":
        target = {
            "goalSoc": goal_soc,
            "source": source,
            "updatedAt": requested.isoformat(),
        }
    return {
        "car": "c10",
        "desiredVersion": int(current.get("desiredVersion") or 0) + 1,
        "target": target,
        "manual": manual,
        "slim": copy.deepcopy(current.get("slim") or {}),
    }


def select_goal(desired):
    target = desired.get("target") or {}
    if target.get("goalSoc") is not None:
        return target["goalSoc"]
    manual = desired.get("manual") or {}
    if manual.get("goalSoc") is not None:
        return manual["goalSoc"]
    slim = desired.get("slim") or {}
    if slim.get("enabled") and slim.get("goalSoc") is not None:
        return slim["goalSoc"]
    return None


def actual_goal_value(actual):
    return (actual or {}).get("rawChargeLimit", (actual or {}).get("chargeLimit"))


def command_action(manual):
    return (manual or {}).get("action", "set-goal")


def cap_soc_voor_status(status):
    soc = (status or {}).get("soc")
    if isinstance(soc, bool) or not isinstance(soc, (int, float)):
        return None
    return min(100, max(50, int(soc) - 1))


def command_matches(manual, measurement):
    measurement = measurement or {}
    action = command_action(manual)
    if action == "set-goal":
        return actual_goal_value(measurement) == manual.get("goalSoc")
    if action == "cap-limit":
        return actual_goal_value(measurement) == manual.get("capSoc")
    if action == "charging-start":
        return measurement.get("charging") is True
    if action == "charging-stop":
        return measurement.get("charging") is False
    if action == "wake":
        return measurement.get("asleep") is False
    return False


def evaluate_command(desired, actual):
    manual = desired.get("manual") or {}
    if not manual:
        return "idle"
    actual = actual or {}
    desired_version = int(desired.get("desiredVersion") or 0)
    completed_version = int(actual.get("completedDesiredVersion") or 0)
    if desired_version and completed_version >= desired_version:
        return "idle"
    if int(actual.get("statusVersion") or 0) <= int(manual.get("baseStatusVersion") or 0):
        return "pending"
    measured = parse_time(actual.get("dataTimestamp"))
    requested = parse_time(manual.get("requestedAt"))
    if actual.get("lastCommandId") == manual["commandId"]:
        status = actual.get("commandStatus")
        if status == "failed":
            return "failed"
        readback = parse_time(actual.get("updatedAt")) or measured
        if (
            status != "confirmed"
            or readback is None
            or requested is None
            or readback < requested
        ):
            return "pending"
        return "confirmed" if command_matches(manual, actual) else "failed"
    fresh = measured is not None and requested is not None and measured >= requested
    if not fresh:
        return "pending"
    return "confirmed" if command_matches(manual, actual) else "pending"


def measurement_confirms(manual, measurement):
    measurement = measurement or {}
    readback = parse_time(measurement.get("updatedAt")) or parse_time(
        measurement.get("dataTimestamp")
    )
    requested = parse_time(manual.get("requestedAt"))
    return bool(
        readback
        and requested
        and readback >= requested
        and command_matches(manual, measurement)
    )


PROTOCOL_FIELDS = {
    "car",
    "statusVersion",
    "sourceRunId",
    "lastCommandId",
    "commandStatus",
    "commandAction",
    "slimDecision",
    "dataTimestamp",
    "updatedAt",
    "error",
    "completedDesiredVersion",
    "lastCommand",
}


def _new_actual(online, measurement, source_run_id, now):
    online = online or {}
    measurement = measurement or online
    online_time = parse_time(online.get("dataTimestamp"))
    measured_time = parse_time(measurement.get("dataTimestamp")) or online_time
    if online_time and measured_time and measured_time < online_time:
        raise StaleUpdate("oudere meting geweigerd")
    online_updated = parse_time(online.get("updatedAt"))
    measurement_updated = parse_time(measurement.get("updatedAt"))
    if online_updated and measurement_updated and measurement_updated < online_updated:
        raise StaleUpdate("oudere readback geweigerd")
    updated = measurement_updated or now
    actual = {
        key: value
        for key, value in measurement.items()
        if key not in PROTOCOL_FIELDS
    }
    for key in ("completedDesiredVersion", "lastCommand"):
        if key in online:
            actual[key] = copy.deepcopy(online[key])
    actual.update({
        "car": "c10",
        "statusVersion": int(online.get("statusVersion") or 0) + 1,
        "sourceRunId": str(source_run_id),
        "chargeLimit": measurement.get("chargeLimit", online.get("chargeLimit")),
        "soc": measurement.get("soc", online.get("soc")),
        "dataTimestamp": measured_time.isoformat() if measured_time else None,
        "updatedAt": updated.isoformat(),
    })
    return actual


def make_actual(desired, online, measurement, command_status, source_run_id, now, error=None):
    actual = _new_actual(online, measurement, source_run_id, now)
    actual.update({
        "lastCommandId": desired["manual"]["commandId"],
        "commandStatus": command_status,
    })
    action = command_action(desired["manual"])
    if action != "set-goal":
        actual["commandAction"] = action
    if error:
        actual["error"] = error
        vorige_tijden = [
            parse_time(online.get("updatedAt")),
            parse_time(measurement.get("updatedAt")),
        ]
        laatste = max((tijd for tijd in vorige_tijden if tijd is not None), default=None)
        fout_tijd = now
        if laatste is not None and fout_tijd <= laatste:
            fout_tijd = laatste + timedelta(milliseconds=1)
        actual["updatedAt"] = fout_tijd.isoformat()
    return actual


def make_observation(desired, online, measurement, source_run_id, now):
    online = online or {}
    actual = _new_actual(online, measurement, source_run_id, now)
    manual = desired.get("manual") or {}
    if manual and online.get("lastCommandId") == manual.get("commandId"):
        status = online.get("commandStatus")
        if status in ("confirmed", "failed"):
            desired_version = int(desired.get("desiredVersion") or 0)
            completed = max(
                int(actual.get("completedDesiredVersion") or 0),
                desired_version,
            )
            actual["completedDesiredVersion"] = completed
            history = {
                "commandId": online["lastCommandId"],
                "commandStatus": status,
                "sourceRunId": online.get("sourceRunId"),
                "updatedAt": online.get("updatedAt"),
            }
            if manual.get("goalSoc") is not None:
                history["goalSoc"] = manual["goalSoc"]
            if manual.get("capSoc") is not None:
                history["capSoc"] = manual["capSoc"]
            if command_action(manual) != "set-goal":
                history["action"] = command_action(manual)
            if online.get("error"):
                history["error"] = online["error"]
            actual["lastCommand"] = history
        else:
            actual["lastCommandId"] = online["lastCommandId"]
            if status:
                actual["commandStatus"] = status
            if online.get("error"):
                actual["error"] = online["error"]
    return actual


def merge_actual(online, candidate):
    if not online:
        return candidate
    if int(candidate.get("statusVersion") or 0) <= int(online.get("statusVersion") or 0):
        return online
    online_time = parse_time(online.get("dataTimestamp"))
    candidate_time = parse_time(candidate.get("dataTimestamp"))
    if online_time and candidate_time and candidate_time < online_time:
        return online
    online_updated = parse_time(online.get("updatedAt"))
    candidate_updated = parse_time(candidate.get("updatedAt"))
    if online_updated and candidate_updated and candidate_updated < online_updated:
        return online
    return candidate


def run_c10_goal(
    desired,
    online,
    adapter,
    source_run_id,
    now,
    desired_guard=None,
    running_publisher=None,
):
    manual = desired.get("manual") or {}
    if not manual:
        return online or {}, "idle"
    online = online or {}
    if int(online.get("statusVersion") or 0) < int(manual.get("baseStatusVersion") or 0):
        return online, "stale"
    command_id = manual["commandId"]
    state = evaluate_command(desired, online)
    if state == "idle":
        return online, "idle"
    if state in ("confirmed", "failed"):
        return online, state
    if online.get("lastCommandId") == command_id and online.get("commandStatus") == "running":
        updated = parse_time(online.get("updatedAt"))
        if updated and 0 <= (now - updated).total_seconds() < RUNNING_TIMEOUT_SECONDS:
            return online, "pending"
    if desired_guard and not desired_guard(command_id):
        return online, "stale"

    measurement = dict(online)
    try:
        measurement = adapter.read_status()
        if command_action(manual) == "cap-limit":
            basis = manual.get("baseChargeLimit")
            if (
                basis is not None and actual_goal_value(measurement) != basis
            ) or cap_soc_voor_status(measurement) != manual.get("capSoc"):
                failed = make_actual(
                    desired, online, measurement, "failed", source_run_id, now, "cap stale"
                )
                merged = merge_actual(online, failed)
                return (merged, "failed") if merged is failed else (merged, "stale")
        running = make_actual(desired, online, measurement, "running", source_run_id, now)
    except StaleUpdate:
        return online, "stale"
    except Exception as fout:
        failed = make_actual(
            desired, online, measurement, "failed", source_run_id, now, type(fout).__name__
        )
        merged = merge_actual(online, failed)
        return (merged, "failed") if merged is failed else (merged, "stale")

    current = merge_actual(online, running)
    if current is not running:
        return current, "stale"
    if desired_guard and not desired_guard(command_id):
        return current, "stale"
    if running_publisher:
        running_publisher(current)

    try:
        execute = getattr(type(adapter), "execute_command", None)
        if execute is not None:
            measurement = execute(adapter, manual, measurement)
        else:
            adapter.set_goal(manual["goalSoc"], command_id)
            measurement = adapter.read_status()
    except Exception as fout:
        failed = make_actual(
            desired, current, measurement, "failed", source_run_id, now, type(fout).__name__
        )
        merged = merge_actual(current, failed)
        return (merged, "failed") if merged is failed else (merged, "stale")

    if desired_guard and not desired_guard(command_id):
        return current, "stale"
    confirmed = measurement_confirms(manual, measurement)
    try:
        final = make_actual(
            desired,
            current,
            measurement,
            "confirmed" if confirmed else "failed",
            source_run_id,
            now,
            None if confirmed else (
                "goal not confirmed"
                if command_action(manual) == "set-goal"
                else f"{command_action(manual)} not confirmed"
            ),
        )
    except StaleUpdate:
        return current, "stale"
    merged = merge_actual(current, final)
    if merged is not final:
        return merged, "stale"
    return merged, "confirmed" if confirmed else "failed"


def run_c10_driver(
    desired,
    online,
    adapter,
    source_run_id,
    now,
    desired_guard=None,
    running_publisher=None,
    read_only=False,
):
    manual = desired.get("manual") or {}
    state = evaluate_command(desired, online) if manual else "idle"
    if manual and state == "pending":
        if read_only:
            return online, "pending"
        return run_c10_goal(
            desired,
            online,
            adapter,
            source_run_id,
            now,
            desired_guard,
            running_publisher,
        )
    measurement = adapter.read_status()
    observed = make_observation(desired, online, measurement, source_run_id, now)
    merged = merge_actual(online, observed)
    if merged is not observed:
        return merged, "stale"
    return merged, "observed"


class FakeAdapter:
    def __init__(self):
        self.charge_limit = int(os.environ.get("FAKE_CHARGE_LIMIT", "95"))
        self.fail_read = os.environ.get("FAKE_FAIL_READ") == "1"
        self.fail_set = os.environ.get("FAKE_FAIL_SET") == "1"
        self.no_change = os.environ.get("FAKE_NO_CHANGE") == "1"

    def read_status(self):
        if self.fail_read:
            raise RuntimeError("fake read failure")
        return {
            "chargeLimit": self.charge_limit,
            "soc": 90,
            "dataTimestamp": datetime.now(timezone.utc).isoformat(),
        }

    def set_goal(self, goal, command_id):
        del command_id
        if self.fail_set:
            raise RuntimeError("fake set failure")
        if not self.no_change:
            self.charge_limit = goal

    def auth_summary(self):
        return {"session": "fake", "logins": 0, "refreshes": 0}

    def close(self):
        pass


def main(argv=None):
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in ("desired", "run"):
        subparser = subparsers.add_parser(name)
        subparser.add_argument("--desired-file", required=True)
        subparser.add_argument("--actual-file", required=True)
        if name == "desired":
            subparser.add_argument("--command-id", required=True)
            subparser.add_argument("--goal-soc", type=int)
            subparser.add_argument("--action", choices=sorted(COMMAND_ACTIONS), default="set-goal")
            subparser.add_argument("--cap-soc", type=int)
            subparser.add_argument("--base-charge-limit", type=int)
            subparser.add_argument("--source", choices=("manual", "slim"), default="manual")
            subparser.add_argument("--requested-at", required=True)
        else:
            subparser.add_argument("--source-run-id", required=True)
    args = parser.parse_args(argv)

    if args.command == "desired":
        current = load_json(args.desired_file, {})
        actual = load_json(args.actual_file, {})
        desired = new_desired(
            current,
            actual,
            args.command_id,
            args.goal_soc,
            args.requested_at,
            action=args.action,
            cap_soc=args.cap_soc,
            base_charge_limit=args.base_charge_limit,
            source=args.source,
        )
        write_json(args.desired_file, desired)
        print(f"requested desiredVersion={desired['desiredVersion']} action={command_action(desired['manual'])}")
        return 0

    desired = load_json(args.desired_file, {})
    if not (desired.get("manual") or {}).get("commandId"):
        print("Geen geldig handmatig desired-doel", file=sys.stderr)
        return 1
    original = load_json(args.actual_file, {})
    desired_version = desired.get("desiredVersion")

    def guard(command_id):
        latest = load_json(args.desired_file, {})
        return (
            latest.get("desiredVersion") == desired_version
            and (latest.get("manual") or {}).get("commandId") == command_id
        )

    actual, state = run_c10_goal(
        desired,
        original,
        FakeAdapter(),
        args.source_run_id,
        datetime.now(timezone.utc),
        guard,
    )
    if actual != original:
        write_json(args.actual_file, actual)
    print(f"fake adapter; state={state} statusVersion={actual.get('statusVersion')}")
    return {"failed": 1, "stale": 2}.get(state, 0)


if __name__ == "__main__":
    sys.exit(main())
