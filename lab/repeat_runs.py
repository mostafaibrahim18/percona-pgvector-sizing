"""Repeat the same build several times, alternating worker counts, to show how stable the timings are.

Runs alternate (2, 4, 2, 4, ...) so no worker count always gets the warmer cache.

Usage:
  TABLE=items_200k python lab/repeat_runs.py --limit 2Gi --mwm 1536MB --workers 2,4 --runs 3
"""
import argparse
import csv
import statistics
import subprocess
from datetime import datetime, timezone

from build_once import run_build
from config import RESULTS_DIR, ROOT, TABLE
from k8s import PortForward, connect

FIELDS = ["finished_at", "table", "rows", "pod_limit", "maintenance_work_mem", "workers", "run",
          "outcome", "build_seconds", "peak_unreclaimable_mib", "peak_devshm_mib", "parallel_possible"]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--limit", default="2Gi")
    p.add_argument("--mwm", default="1536MB")
    p.add_argument("--workers", default="2,4")
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--timeout-min", type=int, default=20)
    args = p.parse_args()
    workers = [int(w) for w in args.workers.split(",")]

    out = RESULTS_DIR / "raw" / f"repeats-{TABLE}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    new_file = not out.exists()

    subprocess.run([str(ROOT / "scripts" / "set-pod-limit.sh"), args.limit], check=True)
    results: dict[int, list[dict]] = {w: [] for w in workers}

    with out.open("a", newline="") as f, PortForward() as pf:
        writer = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        if new_file:
            writer.writeheader()
        with connect() as conn:
            rows = conn.execute(f"SELECT count(*) FROM {TABLE}").fetchone()[0]
        print(f"Table {TABLE}: {rows:,} rows, limit {args.limit}, maintenance_work_mem {args.mwm}")

        total = args.runs * len(workers)
        i = 0
        for run in range(1, args.runs + 1):
            for w in workers:
                i += 1
                print(f"\n[{i}/{total}] run {run}, {w} workers")
                r = run_build(args.mwm, w, pf, args.timeout_min)
                r.pop("_samples", None)
                r.update({"finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                          "table": TABLE, "rows": rows, "pod_limit": args.limit, "run": run})
                writer.writerow(r)
                f.flush()
                results[w].append(r)
                print(f"  -> {r['outcome']:<10} {r['build_seconds']:>7}s  "
                      f"unreclaimable peak {r['peak_unreclaimable_mib']} MiB")

    print(f"\nSummary ({rows:,} rows, limit {args.limit}, maintenance_work_mem {args.mwm})")
    print("workers  runs  outcomes          mean build  min    max    stdev   mean peak")
    for w, rs in results.items():
        t = [r["build_seconds"] for r in rs]
        peaks = [r["peak_unreclaimable_mib"] for r in rs]
        outcomes = ",".join(sorted({r["outcome"] for r in rs}))
        sd = statistics.stdev(t) if len(t) > 1 else 0.0
        print(f"{w:>7}  {len(rs):>4}  {outcomes:<16}  {statistics.mean(t):>8.1f} s  "
              f"{min(t):>5.1f}  {max(t):>5.1f}  {sd:>5.1f}   {statistics.mean(peaks):>6.0f} MiB")
    print(f"\nRows appended to {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
