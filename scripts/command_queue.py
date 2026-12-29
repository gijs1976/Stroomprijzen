import json
import os
import subprocess
import time
import uuid
from datetime import datetime, timezone

import c10_bridge

REPO = "gijs1976/Stroomprijzen"
WORKFLOWS = {
    "leap": "leapmotor-command.yml",
    "tesla": "tesla-command.yml",
}
COMMAND_TIMEOUTS = {"leap": 600, "tesla": 900}
POLL_INTERVAL = 5
RUN_LOOKUP_TIMEOUT = 60


def nieuw_command_id(naam, bron="slim"):
    tijdstempel = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return f"slimladen-{bron}-{naam}-{tijdstempel}-{uuid.uuid4().hex[:10]}"


def log_command_context(actie):
    command_id = os.environ.get("COMMAND_ID", "").strip() or "onbekend"
    bron = os.environ.get("COMMAND_SOURCE", "").strip() or "onbekend"
    aangevraagd = os.environ.get("COMMAND_REQUESTED_AT", "").strip() or "onbekend"
    print(f"Commando {actie}: commandId={command_id}, bron={bron}, aangevraagd={aangevraagd}")


def _run_gh(args, timeout=30):
    try:
        return subprocess.run(
            ["gh", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as fout:
        print(f"gh {' '.join(args)} mislukt: {fout}")
        return None


def lijst_runs(naam):
    if naam not in WORKFLOWS:
        return None
    resultaat = _run_gh([
        "run", "list",
        "--workflow", WORKFLOWS[naam],
        "--repo", REPO,
        "--limit", "50",
        "--json", "databaseId,displayTitle,name,status,conclusion",
    ])
    if resultaat is None or resultaat.returncode != 0:
        if resultaat is not None:
            print(f"Kan commandoruns niet lezen: {resultaat.stderr.strip()[-300:]}")
        return None
    try:
        runs = json.loads(resultaat.stdout)
    except (TypeError, ValueError) as fout:
        print(f"Ongeldige commandorun-response: {fout}")
        return None
    return runs if isinstance(runs, list) else None


def heeft_pending_handmatig_commando(naam):
    runs = lijst_runs(naam)
    if runs is None:
        return None
    slim_prefix = f"slimladen-slim-{naam}-"
    return any(
        run.get("status") != "completed"
        and not str(run.get("displayTitle") or run.get("name") or "").startswith(slim_prefix)
        for run in runs
        if isinstance(run, dict)
    )


def wacht_op_run(naam, command_id, timeout=RUN_LOOKUP_TIMEOUT):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        runs = lijst_runs(naam)
        if runs is not None:
            for run in runs:
                if not isinstance(run, dict):
                    continue
                if command_id in (run.get("displayTitle"), run.get("name")):
                    run_id = run.get("databaseId")
                    if run_id is not None:
                        return str(run_id)
        time.sleep(POLL_INTERVAL)
    return None


def _samenvatting(resultaat):
    uitvoer = ((resultaat.stdout or "") + "\n" + (resultaat.stderr or "")).strip()
    regels = [regel for regel in uitvoer.splitlines() if regel.strip()]
    return regels[-1] if regels else f"gh exit {resultaat.returncode}"


def voer_commando(naam, actie, basis_limiet=None):
    if naam not in WORKFLOWS:
        return False, f"onbekende auto: {naam}"
    if naam == "leap":
        try:
            nieuw_doel_actief = c10_bridge.handmatig_actief_uit_bestanden()
        except (OSError, ValueError):
            return None, "nieuwe C10 desired-status onleesbaar; slim-actie overgeslagen"
        if nieuw_doel_actief:
            return None, "nieuw handmatig C10-doel actief; slim-actie overgeslagen"
    pending = heeft_pending_handmatig_commando(naam)
    if pending is None:
        return None, "pending handmatig commando onbekend; slim-actie overgeslagen"
    if pending:
        return None, "handmatig commando pending; slim-actie overgeslagen"

    command_id = nieuw_command_id(naam, "slim")
    aangevraagd = datetime.now(timezone.utc).isoformat(timespec="seconds")
    args = [
        "workflow", "run", WORKFLOWS[naam],
        "--repo", REPO,
        "--ref", "main",
        "-f", f"actie={actie}",
        "-f", f"clientId={command_id}",
        "-f", "commandSource=slim",
        "-f", f"requestedAt={aangevraagd}",
    ]
    if basis_limiet is not None:
        try:
            basis = int(basis_limiet)
        except (TypeError, ValueError):
            return False, f"ongeldige basis-limiet: {basis_limiet}"
        args.extend(["-f", f"baseChargeLimit={basis}"])
    dispatch = _run_gh(args)
    if dispatch is None:
        return False, "commando-dispatch kon niet worden uitgevoerd"
    if dispatch.returncode != 0:
        return False, _samenvatting(dispatch)

    run_id = wacht_op_run(naam, command_id)
    if run_id is None:
        return False, f"geen workflowrun gevonden voor {command_id}"
    print(f"Wachten op {naam}-commandorun {run_id} ({command_id})")
    watch = _run_gh([
        "run", "watch", run_id,
        "--repo", REPO,
        "--exit-status",
        "--interval", "5",
    ], timeout=COMMAND_TIMEOUTS[naam])
    if watch is None:
        return False, f"time-out of leesfout bij commandorun {run_id}"
    samenvatting = _samenvatting(watch)
    if watch.returncode != 0:
        return False, samenvatting
    return True, samenvatting
