import copy
import json
import sys
from datetime import datetime, timezone

COMMAND_STATE_KEYS = ("limietHerstel",)


def merge_voor_publicatie(online, lokaal):
    samengevoegd = copy.deepcopy(lokaal)
    for sleutel in COMMAND_STATE_KEYS:
        if isinstance(online, dict) and sleutel in online:
            samengevoegd[sleutel] = copy.deepcopy(online[sleutel])
    return samengevoegd


def parse_tijd(waarde):
    if not isinstance(waarde, str) or not waarde:
        return None
    try:
        parsed = datetime.fromisoformat(waarde.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def status_tijd(status):
    for sleutel in ("dataTimestamp", "updatedAt"):
        parsed = parse_tijd(status.get(sleutel))
        if parsed is not None:
            return parsed
    return datetime.min.replace(tzinfo=timezone.utc)


def merge_status_voor_publicatie(online, lokaal):
    if not isinstance(lokaal, dict):
        return copy.deepcopy(online)
    if not isinstance(online, dict) or not online:
        return copy.deepcopy(lokaal)
    if status_tijd(online) >= status_tijd(lokaal):
        return copy.deepcopy(online)
    return copy.deepcopy(lokaal)


def lees_json(pad):
    with open(pad, encoding="utf-8") as handle:
        return json.load(handle)


def main():
    if len(sys.argv) == 3:
        online = lees_json(sys.argv[1])
        lokaal = lees_json(sys.argv[2])
        samengevoegd = merge_voor_publicatie(online, lokaal)
    elif len(sys.argv) == 4 and sys.argv[1] == "status":
        online = lees_json(sys.argv[2])
        lokaal = lees_json(sys.argv[3])
        samengevoegd = merge_status_voor_publicatie(online, lokaal)
    else:
        print("Gebruik: slim_publicatie.py ONLINE_STATE LOKALE_STATE")
        print("Of: slim_publicatie.py status ONLINE_STATUS LOKALE_STATUS")
        return 2
    json.dump(samengevoegd, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
