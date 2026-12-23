#!/usr/bin/env python3
"""Clear one wedding's business data on a server-side build deployment.

Run as root from the checked-out source directory after building the new image:
sudo python3 scripts/deploy/reset-server-data.py --project /home/ubuntu/wedding-management --confirm

It stops the app, creates and verifies an SQLite backup, clears guests/RSVPs/check-ins/gifts/
logs while keeping accounts and migrations, then recreates the app with the latest image.
"""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from deployment_support import backup_database, reset_business_data, write_atomic

HEALTH_TIMEOUT_SECONDS = 60
HEALTH_INTERVAL_SECONDS = 2
BACKUP_SPACE_MARGIN_BYTES = 64 * 1024 * 1024
HEALTH_SCRIPT = """
const base = 'http://127.0.0.1:3000';
const options = () => ({ signal: AbortSignal.timeout(2500) });
const health = await fetch(base + '/api/health', options());
if (!health.ok || (await health.json()).data?.status !== 'ok') process.exit(1);
const page = await fetch(base + '/admin/login', options());
const denied = await fetch(base + '/api/guests', options());
if (page.status !== 200 || denied.status !== 401) process.exit(1);
"""


class ServerReset:
    def __init__(self, project):
        self.project = project
        self.database = project / "data/wedding.db"
        self.files = [project / "docker-compose.yml"]
        for name in ("compose.staging.yml", ".compose.release.yml"):
            path = project / name
            if path.exists():
                self.files.append(path)

    def run(self, arguments, *, capture=False, timeout=600):
        result = subprocess.run(
            arguments,
            cwd=self.project,
            check=True,
            text=True,
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.PIPE if capture else None,
            timeout=timeout,
        )
        return result.stdout.strip() if capture else ""

    def compose(self, *arguments, capture=False, timeout=600):
        command = ["docker", "compose", "--project-directory", str(self.project)]
        for path in self.files:
            command.extend(["-f", str(path)])
        return self.run(command + list(arguments), capture=capture, timeout=timeout)

    def preflight(self):
        if not (self.project / ".env").is_file() or not self.database.is_file():
            raise RuntimeError("Existing .env and data/wedding.db are required")
        container = self.compose("ps", "-a", "-q", "app", capture=True)
        lines = [line for line in container.splitlines() if line.strip()]
        if len(lines) != 1:
            raise RuntimeError("Expected exactly one app container")
        state = json.loads(self.run(["docker", "inspect", lines[0]], capture=True))[0]
        mounted = [m for m in state["Mounts"] if m["Destination"] == "/data"]
        if len(mounted) != 1 or Path(mounted[0]["Source"]).resolve() != self.database.parent.resolve():
            raise RuntimeError("App /data mount does not match project/data")
        if not self.healthy(retries=1):
            raise RuntimeError("Current app is unhealthy; fix it before clearing data")

    def healthy(self, retries=None):
        deadline = time.monotonic() + HEALTH_TIMEOUT_SECONDS
        attempts = 0
        while time.monotonic() < deadline:
            attempts += 1
            try:
                self.compose(
                    "exec", "-T", "app", "node", "--input-type=module", "-e",
                    HEALTH_SCRIPT, capture=True, timeout=10,
                )
                return True
            except (subprocess.SubprocessError, OSError):
                if retries is not None and attempts >= retries:
                    return False
                time.sleep(HEALTH_INTERVAL_SECONDS)
        return False

    def clear(self, *, confirm=False):
        if not confirm:
            raise RuntimeError("Pass --confirm to confirm clearing old wedding business data")
        self.preflight()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        backup_folder = self.project / "backups" / f"reset-{stamp}"
        backup_folder.mkdir(parents=True, mode=0o700)
        backup = backup_folder / "wedding.db"
        wal = Path(str(self.database) + "-wal")
        wal_size = wal.stat().st_size if wal.exists() else 0
        required = self.database.stat().st_size * 2 + wal_size
        if shutil.disk_usage(self.project).free < required + BACKUP_SPACE_MARGIN_BYTES:
            raise RuntimeError("Insufficient disk space for a consistent backup")
        print("Stopping app, taking verified backup, then clearing business data...", flush=True)
        stopped = False
        try:
            self.compose("stop", "app")
            stopped = True
            backup_database(self.database, backup)
            summary = reset_business_data(self.database)
        except Exception:
            if stopped:
                try:
                    self.compose("start", "app")
                except Exception as restart_error:
                    print(f"WARNING: failed to restart previous app: {restart_error}", file=sys.stderr)
            raise
        receipt = {
            "completedAt": datetime.now(timezone.utc).isoformat(),
            "backup": str(backup),
            "removed": summary["removed"],
            "keptUsers": summary["keptUsers"],
        }
        write_atomic(backup_folder / "reset.json", json.dumps(receipt, indent=2))
        print("Recreating app with the latest built image...", flush=True)
        try:
            self.compose("up", "-d", "--no-build", "--no-deps", "--force-recreate", "app")
            if not self.healthy():
                raise RuntimeError("New app failed health checks after data reset")
        except Exception:
            write_atomic(backup_folder / "reset-failed.json", json.dumps(receipt, indent=2))
            raise RuntimeError(
                f"Data was cleared but app did not become healthy. Backup: {backup}"
            )
        write_atomic(self.project / "reset-state.json", json.dumps(receipt, indent=2))
        print(f"Cleared business data: {summary['removed']}")
        print(f"Kept accounts: {summary['keptUsers']}; backup: {backup}")
        print("Accounts, .env, Caddy, ports, migrations and domain were preserved.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path("/home/ubuntu/wedding-management"))
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Required confirmation: permanently clear old wedding business data (backup is kept).",
    )
    args = parser.parse_args()
    if sys.platform != "linux" or os.geteuid() != 0:
        raise RuntimeError("Run on the Linux server using sudo python3")
    import fcntl

    project = args.project.resolve(strict=True)
    os.umask(0o077)
    with (project / ".deployment.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("Another deployment is already running") from error
        ServerReset(project).clear(confirm=args.confirm)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"RESET FAILED: {error}", file=sys.stderr)
        sys.exit(1)
