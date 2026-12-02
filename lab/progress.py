"""Watch a running CREATE INDEX from a second terminal so long builds don't look hung.

Usage:  python lab/progress.py   (Ctrl+C to stop)
"""
import time

from config import PG_CLUSTER
from k8s import kubectl, primary_pod

SQL = (
    "SELECT now()::time(0), phase, tuples_done, tuples_total, blocks_done, blocks_total "
    "FROM pg_stat_progress_create_index"
)


def main() -> None:
    print("time      phase / tuples / blocks")
    while True:
        pod = primary_pod()
        out = kubectl("exec", pod, "-c", "database", "--", "psql", "-X", "-tA", "-F", " | ",
                      "-d", PG_CLUSTER, "-c", SQL, check=False, timeout=20).strip() if pod else ""
        print(out or f"{time.strftime('%H:%M:%S')}  (no index build running)")
        time.sleep(5)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
