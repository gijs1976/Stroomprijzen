import argparse
import copy
import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from c10_diagnostics import veilig_api_bericht
from c10_goal import (
    FakeAdapter,
    evaluate_command,
    new_desired,
    run_c10_driver,
    select_goal,
    write_json,
)


class RemoteState:
    def __init__(self, repo="."):
        self.repo = str(repo)

    def fetch(self):
        subprocess.run(
            ["git", "fetch", "origin", "main"],
            cwd=self.repo,
            check=True,
            capture_output=True,
            text=True,
        )

    def read(self, path, default=None):
        exists = subprocess.run(
            ["git", "ls-tree", "-r", "--name-only", "origin/main", "--", path],
            cwd=self.repo,
            check=True,
            capture_output=True,
            text=True,
        )
        if not exists.stdout.strip():
            return copy.deepcopy(default)
        result = subprocess.run(
            ["git", "show", f"origin/main:{path}"],
            cwd=self.repo,
            check=True,
            capture_output=True,
            text=True,
        )
        data = json.loads(result.stdout)
        if not isinstance(data, dict):
            raise ValueError(f"{path} is geen JSON-object")
        return data


class ActualPublisher:
    def __init__(self, path, repo=".", message="C10 driver status update"):
        self.path = path
        self.repo = str(repo)
        self.message = message

    def _git(self, *args, check=True):
        return subprocess.run(
            ["git", *args],
            cwd=self.repo,
            check=check,
            capture_output=True,
            text=True,
        )

    def publish(self, actual):
        write_json(self.path, actual)
        status = self._git("status", "--porcelain", "--", self.path).stdout.strip()
        if not status:
            return False
        self._git("add", "--", self.path)
        self._git("commit", "-m", self.message)
        for poging in range(1, 4):
            result = self._git("push", "origin", "main", check=False)
            if result.returncode == 0:
                return True
            self._git("fetch", "origin", "main")
            self._git("rebase", "origin/main")
        raise RuntimeError(f"Git-publicatie van {self.path} mislukt")


class DesiredPublisher(ActualPublisher):
    def __init__(self, path, repo="."):
        super().__init__(path, repo, "C10 desired update")

    def _remote_version(self):
        self._git("fetch", "origin", "main")
        result = self._git("show", f"origin/main:{self.path}", check=False)
        if result.returncode != 0:
            return None
        data = json.loads(result.stdout)
        return int(data.get("desiredVersion") or 0)

    def _controleer_basis(self, basis):
        if self._remote_version() != basis:
            raise RuntimeError("Desired is tussentijds gewijzigd; publicatie afgebroken")

    def publish(self, desired):
        basis = int(desired.get("desiredVersion") or 0) - 1
        if basis < 0:
            raise ValueError("desiredVersion ontbreekt")
        self._controleer_basis(basis)
        write_json(self.path, desired)
        status = self._git("status", "--porcelain", "--", self.path).stdout.strip()
        if not status:
            return False
        self._git("add", "--", self.path)
        self._git("commit", "-m", self.message)
        for poging in range(1, 4):
            result = self._git("push", "origin", "main", check=False)
            if result.returncode == 0:
                return True
            self._controleer_basis(basis)
            self._git("rebase", "origin/main")
        raise RuntimeError(f"Git-publicatie van {self.path} mislukt")


class RemoteDesiredGuard:
    def __init__(self, remote, path, desired):
        self.remote = remote
        self.path = path
        self.desired_version = desired.get("desiredVersion")

    def __call__(self, command_id):
        try:
            self.remote.fetch()
            latest = self.remote.read(self.path, {})
        except (OSError, ValueError, subprocess.SubprocessError):
            return False
        return (
            latest.get("desiredVersion") == self.desired_version
            and (latest.get("manual") or {}).get("commandId") == command_id
        )


def build_real_adapter():
    username = os.environ.get("LEAPMOTOR_USERNAME")
    password = os.environ.get("LEAPMOTOR_PASSWORD")
    if not username or not password:
        raise RuntimeError("LEAPMOTOR_USERNAME of LEAPMOTOR_PASSWORD ontbreekt")
    from c10_adapter import C10Adapter, SessionStore

    session_dir = os.environ.get("C10_SESSION_DIR", "/tmp/stroomprijzen-c10-session")
    work_dir = os.environ.get("C10_WORK_DIR", "/tmp/stroomprijzen-c10-work")
    return C10Adapter(
        SessionStore(session_dir, work_dir),
        username,
        password,
        os.environ.get("LEAPMOTOR_PIN"),
        os.environ.get("C10_APP_CERT", "/tmp/stroomprijzen-c10-certs/app_cert.pem"),
        os.environ.get("C10_APP_KEY", "/tmp/stroomprijzen-c10-certs/app_key.pem"),
        vin=os.environ.get("C10_VIN") or None,
        force_login=os.environ.get("C10_FORCE_LOGIN") == "true",
    )


def _werk_slim_sessie_bij(desired, legacy_slim, online, actual, state, now):
    manual = desired.get("manual") or {}
    command_id = manual.get("commandId")
    if not command_id:
        return
    if state in ("confirmed", "failed"):
        command = actual
        if actual.get("lastCommandId") != command_id:
            return
        status = actual.get("commandStatus")
    elif state == "observed" and online.get("lastCommandId") == command_id:
        command = online
        status = online.get("commandStatus")
    else:
        return
    if status != "confirmed":
        return
    action = manual.get("action", "set-goal")
    source = manual.get("source", "manual")
    slim_actief = (legacy_slim.get("slim") or {}).get(
        "leap", (desired.get("slim") or {}).get("enabled")
    )
    if action not in ("charging-start", "charging-stop"):
        return
    if source == "manual" and not slim_actief:
        return
    presentation = copy.deepcopy(
        actual.get("slimDecision") or online.get("slimDecision") or {}
    )
    presentation.setdefault("enabled", bool(slim_actief))
    presentation.setdefault("updatedAt", now.isoformat())
    if action == "charging-start":
        presentation["appLaden"] = actual.get("charging") is True
    else:
        presentation["appLaden"] = False
        if source == "slim":
            presentation["laatsteSlimStop"] = (
                command.get("updatedAt") or actual.get("updatedAt") or now.isoformat()
            )
            soc = command.get("soc")
            presentation["laatsteSlimStopSoc"] = (
                soc if soc is not None else actual.get("soc")
            )
    actual["slimDecision"] = presentation


def run_driver(
    args,
    remote,
    adapter,
    now,
    publisher,
    desired_publisher=None,
    slim_decider=None,
    read_only=False,
):
    desired = remote.read(args.desired_file, {})
    legacy_slim = remote.read("slim-state.json", {})
    if hasattr(adapter, "configureer_doel"):
        slim_actief = (legacy_slim.get("slim") or {}).get(
            "leap", (desired.get("slim") or {}).get("enabled")
        )
        adapter.configureer_doel(select_goal(desired), bool(slim_actief))
    online = remote.read(args.actual_file, {})
    guard = RemoteDesiredGuard(remote, args.desired_file, desired)
    actual, state = run_c10_driver(
        desired,
        online,
        adapter,
        args.source_run_id,
        now,
        guard,
        publisher.publish,
        read_only=read_only,
    )

    if online.get("slimDecision") is not None:
        actual["slimDecision"] = copy.deepcopy(online["slimDecision"])
    _werk_slim_sessie_bij(desired, legacy_slim, online, actual, state, now)
    decision = None
    if not read_only and state != "stale" and evaluate_command(desired, actual) == "idle" and slim_decider is not None:
        try:
            decision = slim_decider(desired, legacy_slim, actual, now)
        except Exception as fout:
            presentation = copy.deepcopy(actual.get("slimDecision") or {})
            presentation.update({
                "enabled": bool((legacy_slim.get("slim") or {}).get("leap")),
                "error": type(fout).__name__,
                "errorUpdatedAt": now.isoformat(),
            })
            presentation.setdefault("updatedAt", now.isoformat())
            decision = {"presentation": presentation, "command": None}
    if decision is not None:
        actual["slimDecision"] = copy.deepcopy(decision["presentation"])
    publisher.publish(actual)

    command = (decision or {}).get("command")
    if not command or desired_publisher is None:
        return actual, state
    kwargs = {
        "action": command["action"],
        "source": command.get("source", "slim"),
    }
    if command.get("capSoc") is not None:
        kwargs["cap_soc"] = command["capSoc"]
    if command.get("baseChargeLimit") is not None:
        kwargs["base_charge_limit"] = command["baseChargeLimit"]
    requested = new_desired(
        desired,
        actual,
        f"slim-{uuid.uuid4().hex}",
        None,
        now.isoformat(),
        **kwargs,
    )
    desired_publisher.publish(requested)
    requested_guard = RemoteDesiredGuard(remote, args.desired_file, requested)
    command_online = copy.deepcopy(actual)
    actual, state = run_c10_driver(
        requested,
        actual,
        adapter,
        args.source_run_id,
        now,
        requested_guard,
        publisher.publish,
        read_only=read_only,
    )
    presentation = copy.deepcopy(decision["presentation"])
    if state != "confirmed":
        vorige = online.get("slimDecision") or {}
        for key in ("appLaden", "laatsteSlimStop", "laatsteSlimStopSoc"):
            if key in vorige:
                presentation[key] = copy.deepcopy(vorige[key])
            elif key == "appLaden":
                presentation[key] = False
            else:
                presentation.pop(key, None)
    actual["slimDecision"] = presentation
    actual["slimDecision"]["commandId"] = requested["manual"]["commandId"]
    actual["slimDecision"]["commandStatus"] = state
    _werk_slim_sessie_bij(requested, legacy_slim, command_online, actual, state, now)
    publisher.publish(actual)
    return actual, state


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--desired-file", default=os.environ.get("C10_DESIRED_FILE", "desired/c10.json"))
    parser.add_argument("--actual-file", default=os.environ.get("C10_ACTUAL_FILE", "actual/c10.json"))
    parser.add_argument("--source-run-id", default=os.environ.get("GITHUB_RUN_ID", "local"))
    parser.add_argument("--fake", action="store_true")
    args = parser.parse_args(argv)
    remote = RemoteState(Path.cwd())
    adapter = FakeAdapter() if args.fake else build_real_adapter()
    success = False
    summary = {}
    try:
        remote.fetch()
        publisher = ActualPublisher(args.actual_file, Path.cwd())
        extra = {}
        if not args.fake:
            from c10_slim import evalueer_slim

            extra = {
                "desired_publisher": DesiredPublisher(args.desired_file, Path.cwd()),
                "slim_decider": evalueer_slim,
            }
        actual, state = run_driver(
            args,
            remote,
            adapter,
            datetime.now(timezone.utc),
            publisher,
            read_only=os.environ.get("C10_READ_ONLY") == "true",
            **extra,
        )
        summary = adapter.auth_summary() if hasattr(adapter, "auth_summary") else {}
        success = state not in ("failed", "stale")
    except Exception:
        if hasattr(adapter, "auth_summary"):
            summary = adapter.auth_summary()
        print(f"C10-sessie bij fout: {summary}", file=sys.stderr)
        raise
    finally:
        if args.fake:
            adapter.close()
        else:
            adapter.close(save=success)
    print(
        f"adapter={'fake' if args.fake else 'real'}; state={state}; "
        f"statusVersion={actual.get('statusVersion')}; session={summary}"
    )
    if success and os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as handle:
            handle.write("cache-save=true\n")
    return {"failed": 1, "stale": 2}.get(state, 0)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as fout:
        print(
            f"C10-driver mislukt: {type(fout).__name__}: {veilig_api_bericht(fout)}",
            file=sys.stderr,
        )
        sys.exit(1)
