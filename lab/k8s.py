"""Small kubectl wrappers: credentials, pod state, and a self-healing port-forward."""
import base64
import json
import socket
import subprocess
import time

import psycopg
from pgvector.psycopg import register_vector

from config import LABEL_PRIMARY, LOCAL_PG_PORT, NAMESPACE, PG_CLUSTER


def kubectl(*args: str, check: bool = True, timeout: int = 60) -> str:
    out = subprocess.run(
        ["kubectl", "-n", NAMESPACE, *args],
        capture_output=True, text=True, timeout=timeout,
    )
    if check and out.returncode != 0:
        raise RuntimeError(f"kubectl {' '.join(args)} failed: {out.stderr.strip()}")
    return out.stdout


def primary_pod() -> str:
    return kubectl("get", "pod", "-l", LABEL_PRIMARY,
                   "-o", "jsonpath={.items[0].metadata.name}", check=False).strip()


def credentials() -> dict:
    """User, password and database from the secret the Operator creates."""
    secret = json.loads(kubectl("get", "secret", f"{PG_CLUSTER}-pguser-{PG_CLUSTER}", "-o", "json"))
    data = {k: base64.b64decode(v).decode() for k, v in secret["data"].items()}
    return {"user": data["user"], "password": data["password"], "dbname": data["dbname"]}


def database_container_state(pod: str) -> dict:
    """Restart count and the last termination reason of the database container."""
    raw = kubectl("get", "pod", pod, "-o", "json", check=False)
    if not raw:
        return {}
    for cs in json.loads(raw).get("status", {}).get("containerStatuses", []):
        if cs["name"] == "database":
            last = cs.get("lastState", {}).get("terminated", {}) or {}
            return {
                "restart_count": cs.get("restartCount", 0),
                "ready": cs.get("ready", False),
                "last_reason": last.get("reason", ""),
                "last_exit_code": last.get("exitCode", ""),
                "last_finished": last.get("finishedAt", ""),
            }
    return {}


def terminate_stray_builds() -> int:
    """Kill CREATE INDEX statements left running by a client that went away.

    PostgreSQL doesn't notice a dropped client while a CREATE INDEX is busy, so a
    build interrupted with Ctrl+C keeps running (and keeps its /dev/shm segment)
    until it finishes. Run as the postgres superuser inside the database container.
    """
    pod = primary_pod()
    if not pod:
        return 0
    sql = ("SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity "
           "WHERE query ILIKE 'CREATE INDEX%' AND pid <> pg_backend_pid()")
    out = kubectl("exec", pod, "-c", "database", "--", "psql", "-X", "-tA", "-d", PG_CLUSTER,
                  "-c", sql, check=False, timeout=30).strip()
    n = int(out) if out.isdigit() else 0
    if n:
        print(f"  terminated {n} leftover CREATE INDEX backend(s)")
        time.sleep(3)
    return n


def wait_database_ready(timeout: int = 600) -> str:
    """Wait until a primary pod exists and its database container is ready."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        pod = primary_pod()
        if pod and database_container_state(pod).get("ready"):
            return pod
        time.sleep(5)
    raise TimeoutError("database container did not become ready")


# Local port of the active port-forward; connect() uses it.
ACTIVE_PORT = LOCAL_PG_PORT


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class PortForward:
    """kubectl port-forward to the primary pod that can be restarted after a pod restart.

    Uses a fresh free local port on every start, so a port held by a stale
    port-forward (or anything else) can't block it.
    """

    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.port = LOCAL_PG_PORT

    def start(self) -> None:
        # The <cluster>-primary Service has no selector (the Operator manages its
        # endpoints), and kubectl cannot port-forward to such a Service.
        # Forward to the current primary pod instead.
        global ACTIVE_PORT
        self.stop()
        pod = wait_database_ready()
        self.port = free_port()
        ACTIVE_PORT = self.port
        self.proc = subprocess.Popen(
            ["kubectl", "-n", NAMESPACE, "port-forward",
             f"pod/{pod}", f"{self.port}:5432"],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
        )
        for _ in range(60):
            if self.proc.poll() is not None:
                raise RuntimeError(f"port-forward exited: {self.proc.stderr.read().strip()}")
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=1):
                    return
            except OSError:
                time.sleep(0.5)
        raise RuntimeError("port-forward did not come up")

    def healthy(self) -> bool:
        if not self.proc or self.proc.poll() is not None:
            return False
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=2):
                return True
        except OSError:
            return False

    def ensure(self) -> None:
        """Restart the port-forward if it died (kubectl can drop it under heavy load)."""
        if not self.healthy():
            print("  port-forward was down, restarting it")
            self.start()

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=10)
        self.proc = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()


def connect(autocommit: bool = True) -> psycopg.Connection:
    creds = credentials()
    conn = psycopg.connect(
        host="127.0.0.1", port=ACTIVE_PORT, autocommit=autocommit,
        user=creds["user"], password=creds["password"], dbname=creds["dbname"],
        connect_timeout=10,
    )
    register_vector(conn)
    return conn
