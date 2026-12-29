import argparse
import copy

from c10_goal import (
    actual_goal_value,
    load_json,
    parse_time,
    select_goal,
    write_json,
)


def doel_uit_bestanden(desired_path="desired/c10.json"):
    return select_goal(load_json(desired_path, {}))


def doel_uit_slim_state(state):
    for key in ("limietHerstel", "laatsteLimiet"):
        value = (state.get(key) or {}).get("leap")
        if isinstance(value, (int, float)) and not isinstance(value, bool) and 50 <= value <= 100:
            return int(value)
    return None


def initialiseer_desired(current, actual, slim_state, requested_at):
    if (current.get("manual") or {}).get("commandId"):
        raise ValueError("Er is al een actief handmatig commando")
    requested = parse_time(requested_at)
    if requested is None:
        raise ValueError("requestedAt is geen geldige ISO-tijd")
    target = doel_uit_slim_state(slim_state)
    if target is None:
        target = actual_goal_value(actual)
    if isinstance(target, bool) or not isinstance(target, (int, float)) or not 50 <= target <= 100:
        raise ValueError("Geen geldig bestaand C10-doel gevonden")
    slim = copy.deepcopy(current.get("slim") or {})
    if "enabled" not in slim:
        slim["enabled"] = bool((slim_state.get("slim") or {}).get("leap"))
    return {
        "car": "c10",
        "desiredVersion": int(current.get("desiredVersion") or 0) + 1,
        "target": {
            "goalSoc": int(target),
            "source": "migration",
            "updatedAt": requested.isoformat(),
        },
        "manual": {},
        "slim": slim,
    }


def presenteer_doel(status, target_soc, slim_actief):
    result = copy.deepcopy(status or {})
    raw = actual_goal_value(result)
    result["rawChargeLimit"] = raw
    if (
        slim_actief
        and isinstance(target_soc, (int, float))
        and not isinstance(target_soc, bool)
        and isinstance(raw, (int, float))
        and not isinstance(raw, bool)
        and raw < target_soc
    ):
        result["chargeLimit"] = target_soc
        result["limietVerlaagd"] = True
    else:
        result["chargeLimit"] = raw
        result["limietVerlaagd"] = False
    return result


def doel_voor_beslissing(status, target_soc):
    result = copy.deepcopy(status or {})
    result["rawChargeLimit"] = actual_goal_value(result)
    if target_soc is not None:
        result["chargeLimit"] = target_soc
    return result


def handmatig_actief(desired, actual):
    manual = (desired or {}).get("manual") or {}
    command_id = manual.get("commandId")
    if not command_id:
        return False
    desired_version = int((desired or {}).get("desiredVersion") or 0)
    completed = int((actual or {}).get("completedDesiredVersion") or 0)
    if desired_version and completed >= desired_version:
        return False
    if (actual or {}).get("lastCommandId") == command_id and (actual or {}).get("commandStatus") in ("confirmed", "failed"):
        return False
    return True


def handmatig_actief_uit_bestanden(desired_path="desired/c10.json", actual_path="actual/c10.json"):
    desired = load_json(desired_path, {})
    actual = load_json(actual_path, {})
    return handmatig_actief(desired, actual)


def main(argv=None):
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    init = subparsers.add_parser("init")
    init.add_argument("--desired-file", default="desired/c10.json")
    init.add_argument("--actual-file", default="actual/c10.json")
    init.add_argument("--slim-state-file", default="slim-state.json")
    init.add_argument("--requested-at", required=True)
    args = parser.parse_args(argv)
    current = load_json(args.desired_file, {})
    actual = load_json(args.actual_file, {})
    slim_state = load_json(args.slim_state_file, {})
    desired = initialiseer_desired(current, actual, slim_state, args.requested_at)
    write_json(args.desired_file, desired)
    print(f"target={select_goal(desired)} desiredVersion={desired['desiredVersion']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
