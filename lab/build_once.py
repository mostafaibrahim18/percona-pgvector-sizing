"""Run one HNSW build and report time, peak memory, the 'no longer fits' NOTICE and OOMKills.

Usage:
  python lab/build_once.py --mwm 256MB --workers 2
  python lab/build_once.py --mwm 1536MB --workers 2
"""
import argparse
import json
import time

import psycopg

from config import INDEX, TABLE
from k8s import (PortForward, connect, database_container_state, kubectl, primary_pod,
                 terminate_stray_builds, wait_database_ready)
from monitor import MemoryMonitor

MiB = 1024 * 1024


def save_evidence(pod: str, mwm: str, workers: int, result: dict) -> None:
    """Save `kubectl get pod` and the container's Last State right after a kill,
    so the proof doesn't depend on catching it live."""
    from datetime import datetime

    from config import RESULTS_DIR, TABLE
    folder = RESULTS_DIR / "raw" / "evidence"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = folder / f"{stamp}_{TABLE}_{result.get('pod_limit_mib')}Mi_{mwm}_w{workers}.txt"
    get_pod = kubectl("get", "pod", pod, check=False)
    describe = kubectl("describe", "pod", pod, check=False)
    lines = describe.splitlines()
    last_state = []
    for i, line in enumerate(lines):
        if "Last State" in line:
            last_state = lines[i:i + 7]
            break
    text = (
        f"$ kubectl -n postgres-operator get pod {pod}\n{get_pod}\n"
        f"$ kubectl -n postgres-operator describe pod {pod} | grep -A6 \"Last State\"\n"
        + "\n".join(last_state) + "\n"
    )
    path.write_text(text)
    print("\n" + text)
    print(f"  evidence saved: {path.relative_to(RESULTS_DIR.parent)}")


def run_build(mwm: str, workers: int, pf: PortForward, timeout_min: int = 0) -> dict:
    pod = wait_database_ready()
    terminate_stray_builds()
    before = database_container_state(pod)
    notices: list[str] = []

    pf.ensure()
    conn = connect()
    conn.execute(f"DROP INDEX IF EXISTS {INDEX}")
    # Only keep pgvector's "graph no longer fits" NOTICE, not unrelated ones.
    conn.add_notice_handler(
        lambda d: notices.append(d.message_primary) if "no longer fits" in (d.message_primary or "") else None
    )
    conn.execute(f"SET maintenance_work_mem = '{mwm}'")
    conn.execute(f"SET max_parallel_maintenance_workers = {int(workers)}")

    # PostgreSQL only allows a parallel index build when the table's heap is at least
    # min_parallel_table_scan_size (8MB by default), unless the table sets parallel_workers.
    # 1536-dim vectors are stored out of line (TOAST), so the heap is tiny: ~60 bytes a row.
    heap_bytes, min_scan, reloption = conn.execute(
        "SELECT pg_relation_size(c.oid), "
        "pg_size_bytes(current_setting('min_parallel_table_scan_size')), "
        "(SELECT option_value FROM pg_options_to_table(c.reloptions) WHERE option_name = 'parallel_workers') "
        "FROM pg_class c WHERE c.oid = %s::regclass", (TABLE,)).fetchone()
    parallel_possible = workers > 0 and (heap_bytes >= min_scan or (reloption and int(reloption) > 0))
    if workers > 0 and not parallel_possible:
        print(f"  note: heap is {heap_bytes / 1024 / 1024:.1f} MB, below min_parallel_table_scan_size "
              f"({min_scan / 1024 / 1024:.0f} MB), so PostgreSQL builds this index serially "
              f"(set the table's parallel_workers to force a parallel build)")
    # Optional cap: a build that is still running after timeout_min is cancelled and
    # recorded as "too_slow" (it survived, but nobody would wait for it).
    conn.execute(f"SET statement_timeout = '{int(timeout_min)}min'")

    mon = MemoryMonitor(pod)
    mon.start()
    time.sleep(1.5)  # baseline sample before the build starts

    start, error = time.time(), ""
    try:
        conn.execute(f"CREATE INDEX {INDEX} ON {TABLE} USING hnsw (embedding vector_cosine_ops)")
    except psycopg.Error as e:
        error = str(e).strip().splitlines()[0]
    seconds = round(time.time() - start, 1)
    time.sleep(1.5)
    mon.stop()
    try:
        conn.close()
    except Exception:
        pass

    # Did the container get killed? Give the kubelet a moment to report it.
    after = database_container_state(pod)
    if error:
        for _ in range(12):
            after = database_container_state(pod)
            if after.get("restart_count", 0) > before.get("restart_count", 0):
                break
            time.sleep(5)

    container_restarted = after.get("restart_count", 0) > before.get("restart_count", 0)
    oom_in_cgroup = (mon.last("oom_kill") or 0) > (mon.first("oom_kill") or 0)
    if container_restarted and after.get("last_reason") == "OOMKilled":
        outcome = "oomkilled"
    elif "statement timeout" in error:
        outcome = "too_slow"
    elif oom_in_cgroup or error:
        outcome = "failed"
    elif notices:
        outcome = "spilled"
    else:
        outcome = "in_memory"

    result = {
        "pod_limit_mib": (mon.first("limit") or 0) // MiB if isinstance(mon.first("limit"), int) else mon.first("limit"),
        "maintenance_work_mem": mwm,
        "workers": workers,
        "parallel_possible": parallel_possible,
        "heap_mib": round(heap_bytes / 1024 / 1024, 1),
        "outcome": outcome,
        "build_seconds": seconds,
        "peak_unreclaimable_mib": mon.peak("unreclaimable") // MiB,
        "peak_current_mib": mon.peak("current") // MiB,
        "peak_shmem_mib": mon.peak("shmem") // MiB,
        "peak_devshm_mib": mon.peak("devshm") // MiB,
        "peak_anon_mib": mon.peak("anon") // MiB,
        "baseline_current_mib": (mon.first("current") or 0) // MiB,
        "notice": notices[0] if notices else "",
        "error": error,
        "restart_count": after.get("restart_count"),
        "last_reason": after.get("last_reason"),
        "samples": len(mon.samples),
        "_samples": mon.samples,  # full time series, written to a file by run_grid.py
    }

    if container_restarted:
        save_evidence(pod, mwm, workers, result)
        print("  container restarted, waiting for PostgreSQL to come back...")
        wait_database_ready()
        pf.start()  # the old port-forward pointed at the killed container
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mwm", default="256MB", help="maintenance_work_mem, e.g. 256MB, 1GB")
    parser.add_argument("--workers", type=int, default=2, help="max_parallel_maintenance_workers")
    parser.add_argument("--timeout-min", type=int, default=0, help="cancel builds after N minutes (0 = no cap)")
    args = parser.parse_args()

    with PortForward() as pf:
        print(f"Building HNSW on pod {primary_pod()} with maintenance_work_mem={args.mwm}, workers={args.workers}")
        result = run_build(args.mwm, args.workers, pf, args.timeout_min)
    result.pop("_samples", None)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
