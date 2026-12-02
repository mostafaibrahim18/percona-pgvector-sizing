"""Rebuild the HNSW index across pod memory limits x maintenance_work_mem x parallel workers.

Every cell appends one row to the results CSV, so the grid is resumable:
stop it any time (Ctrl+C) and rerun the same command to continue.

Usage:
  python lab/run_grid.py                       # default grid
  python lab/run_grid.py --dry-run             # print the plan only
  python lab/run_grid.py --limits 2Gi,4Gi --mwm 256MB,2GB --workers 2
"""
import argparse
import csv
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from build_once import run_build
from config import RESULTS_DIR, ROOT, TABLE
from k8s import PortForward, connect

FIELDS = [
    "finished_at", "rows", "pod_limit", "pod_limit_mib", "maintenance_work_mem", "workers",
    "outcome", "build_seconds", "spill_after_tuples",
    "peak_unreclaimable_mib", "peak_current_mib", "peak_shmem_mib", "peak_devshm_mib",
    "peak_anon_mib", "baseline_current_mib", "notice", "error", "restart_count", "last_reason",
    "samples",
]
SAMPLE_FIELDS = ["t", "current", "limit", "anon", "shmem", "file", "unreclaimable", "devshm", "oom_kill"]


def csv_list(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


def done_cells(path) -> set[tuple]:
    if not path.exists():
        return set()
    with path.open() as f:
        return {(r["pod_limit"], r["maintenance_work_mem"], r["workers"]) for r in csv.DictReader(f)}


def set_pod_limit(limit: str) -> None:
    subprocess.run([str(ROOT / "scripts" / "set-pod-limit.sh"), limit], check=True)


def spill_tuples(notice: str) -> str:
    # "hnsw graph no longer fits into maintenance_work_mem after 38709 tuples"
    parts = notice.split()
    return parts[-2] if notice and len(parts) >= 2 and parts[-2].isdigit() else ""


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--limits", default="2Gi,3Gi,4Gi,5Gi", help="pod memory limits")
    p.add_argument("--mwm", default="256MB,1GB,2GB,3GB,4GB", help="maintenance_work_mem values")
    p.add_argument("--workers", default="2,0", help="max_parallel_maintenance_workers values")
    p.add_argument("--out", default=str(RESULTS_DIR / "raw" / f"grid-{TABLE}.csv"))
    p.add_argument("--timeout-min", type=int, default=20,
                   help="cancel a build after N minutes and record it as too_slow (0 = no cap)")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()

    limits, mwms, workers = csv_list(args.limits), csv_list(args.mwm), csv_list(args.workers)
    out = Path(args.out)
    samples_dir = out.parent / "samples" / out.stem
    samples_dir.mkdir(parents=True, exist_ok=True)

    plan = [(l, m, w) for l in limits for w in workers for m in mwms]
    done = done_cells(out)
    todo = [c for c in plan if c not in done]
    print(f"Grid: {len(plan)} cells, {len(plan) - len(todo)} already done, {len(todo)} to run")
    for c in todo:
        print(f"  limit={c[0]:>5}  maintenance_work_mem={c[1]:>6}  workers={c[2]}")
    if args.dry_run or not todo:
        return

    new_file = not out.exists()
    with out.open("a", newline="") as f, PortForward() as pf:
        writer = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        if new_file:
            writer.writeheader()

        with connect() as conn:
            rows = conn.execute(f"SELECT count(*) FROM {TABLE}").fetchone()[0]
        print(f"Table {TABLE}: {rows:,} rows")

        current_limit = None
        for i, (limit, mwm, w) in enumerate(todo, 1):
            if limit != current_limit:
                pf.stop()
                set_pod_limit(limit)
                pf.start()
                current_limit = limit

            print(f"\n[{i}/{len(todo)}] limit={limit} maintenance_work_mem={mwm} workers={w}")
            t0 = time.time()
            r = run_build(mwm, int(w), pf, args.timeout_min)
            samples = r.pop("_samples", [])

            r.update({
                "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "rows": rows, "pod_limit": limit, "workers": w,
                "spill_after_tuples": spill_tuples(r.get("notice", "")),
            })
            writer.writerow(r)
            f.flush()

            name = f"{limit}_{mwm}_w{w}.csv"
            with (samples_dir / name).open("w", newline="") as sf:
                sw = csv.DictWriter(sf, fieldnames=SAMPLE_FIELDS, extrasaction="ignore")
                sw.writeheader()
                sw.writerows(samples)

            print(f"  -> {r['outcome']:<10} {r['build_seconds']:>7}s  "
                  f"unreclaimable peak {r['peak_unreclaimable_mib']} MiB  "
                  f"(cell took {time.time() - t0:.0f}s)")

    print(f"\nDone. Results: {out}")


if __name__ == "__main__":
    main()
