import c10_bridge
import slim_charging
from c10_goal import actual_goal_value, cap_soc_voor_status, select_goal


def evalueer_slim(desired, slim_state, actual, now):
    state = slim_charging.maak_state(slim_state or {})
    enabled = (state.get("slim") or {}).get("leap") is True
    vorige_decision = actual.get("slimDecision") or {}
    presentation = {
        "enabled": enabled,
        "updatedAt": now.isoformat(),
        "laadblokken": {"uren": [], "melding": "", "nodig": None},
        "appLaden": False,
        "teLangzaam": "",
        "action": None,
        "reason": "slim uit",
        "laatsteSlimStop": vorige_decision.get("laatsteSlimStop"),
        "laatsteSlimStopSoc": vorige_decision.get("laatsteSlimStopSoc"),
    }
    if not enabled:
        return {"presentation": presentation, "command": None}

    doel = select_goal(desired)
    status = c10_bridge.doel_voor_beslissing(actual, doel)
    punten = slim_charging.haal_prijzen(now)
    uren, melding, nodig = slim_charging.blok_voor_auto(
        "leap", state, punten, now, status
    )
    action, reason = slim_charging.beslis("leap", status, state, uren, now, c10_doel=doel)
    presentation.update({
        "laadblokken": {
            "uren": [int(uur.timestamp() * 1000) for uur in uren],
            "melding": melding,
            "nodig": nodig,
        },
        "laatsteSoc": status.get("soc"),
        "laatsteLimiet": status.get("chargeLimit"),
        "teLangzaam": slim_charging.te_langzaam_melding("leap", status, state, now),
        "action": action,
        "reason": reason,
    })

    vorige_app_laden = bool(
        vorige_decision.get(
            "appLaden",
            (state.get("appLaden") or {}).get("leap"),
        )
    )
    app_laden = vorige_app_laden
    if action == "charging-start":
        app_laden = True
    klaar = (
        status.get("soc") is not None
        and status.get("chargeLimit") is not None
        and status["soc"] >= status["chargeLimit"]
    )
    if action == "charging-stop" or klaar or status.get("plugged") is not True:
        app_laden = False
    presentation["appLaden"] = app_laden
    if vorige_app_laden and not app_laden:
        presentation["laatsteSlimStop"] = now.isoformat()
        presentation["laatsteSlimStopSoc"] = status.get("soc")

    command = None
    if action:
        command = {"action": action, "source": "slim"}
        if action == "cap-limit":
            command["capSoc"] = cap_soc_voor_status(status)
            command["baseChargeLimit"] = actual_goal_value(status)
    return {"presentation": presentation, "command": command}
