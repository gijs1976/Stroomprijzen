import argparse
import copy
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from c10_goal import FakeAdapter, run_c10_driver, select_goal, write_json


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
    def __init__(self, path, repo="."):
        self.path = path
        self.repo = str(repo)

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
        self._git("commit", "-m", "C10 driver status update")
        for poging in range(1, 4):
            result = self._git("push", "origin", "main", check=False)
            if result.returncode == 0:
                return True
            self._git("fetch", "origin", "main")
            self._git("rebase", "origin/main")
        raise RuntimeError("Git-publicatie van actual mislukt")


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
    )


def run_driver(args, remote, adapter, now, publisher):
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
    )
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
    try:
        remote.fetch()
        publisher = ActualPublisher(args.actual_file, Path.cwd())
        actual, state = run_driver(
            args,
            remote,
            adapter,
            datetime.now(timezone.utc),
            publisher,
        )
        summary = adapter.auth_summary() if hasattr(adapter, "auth_summary") else {}
    finally:
        adapter.close()
    print(
        f"adapter={'fake' if args.fake else 'real'}; state={state}; "
        f"statusVersion={actual.get('statusVersion')}; session={summary}"
    )
    return {"failed": 1, "stale": 2}.get(state, 0)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as fout:
        print(f"C10-driver mislukt: {type(fout).__name__}", file=sys.stderr)
        sys.exit(1)
