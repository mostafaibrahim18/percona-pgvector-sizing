"""Sample the database container's cgroup v2 memory while a build runs.

Reads, from inside the container:
  memory.current        total memory charged to the container
  memory.stat  shmem    the part of it that is shared memory (/dev/shm + shared_buffers)
  memory.events oom_kill
  df /dev/shm           bytes used on the RAM-backed shared memory mount
"""
import threading
import time

from k8s import kubectl

PROBE = (
    "cd /sys/fs/cgroup && "
    "echo current $(cat memory.current) && "
    "echo limit $(cat memory.max) && "
    "grep -E '^(shmem|anon|file) ' memory.stat && "
    "grep -E '^oom_kill ' memory.events && "
    "echo devshm $(df -B1 --output=used /dev/shm | tail -1)"
)


def read_cgroup(pod: str) -> dict:
    # kubectl exec can be slow while the container sits at its memory limit,
    # or fail outright once it is killed. A missed sample is fine; a crash is not.
    try:
        out = kubectl("exec", pod, "-c", "database", "--", "sh", "-c", PROBE, check=False, timeout=20)
    except Exception:
        return {}
    sample = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2:
            key, value = parts
            sample[key] = int(value) if value.isdigit() else value
    # Memory the kernel cannot reclaim: process memory + shared memory.
    # (memory.current also counts page cache, which is reclaimed before any OOM.)
    if isinstance(sample.get("anon"), int) and isinstance(sample.get("shmem"), int):
        sample["unreclaimable"] = sample["anon"] + sample["shmem"]
    return sample


class MemoryMonitor(threading.Thread):
    """Background thread that keeps the peak of each metric during a build."""

    def __init__(self, pod: str, interval: float = 1.0) -> None:
        super().__init__(daemon=True)
        self.pod, self.interval = pod, interval
        self.samples: list[dict] = []
        self._stop = threading.Event()

    def run(self) -> None:
        t0 = time.time()
        while not self._stop.is_set():
            s = read_cgroup(self.pod)
            if s:
                s["t"] = round(time.time() - t0, 1)
                self.samples.append(s)
            self._stop.wait(self.interval)

    def stop(self) -> None:
        self._stop.set()
        self.join(timeout=15)

    def peak(self, key: str) -> int:
        vals = [s[key] for s in self.samples if isinstance(s.get(key), int)]
        return max(vals) if vals else 0

    def first(self, key: str):
        return next((s[key] for s in self.samples if key in s), None)

    def last(self, key: str):
        return next((s[key] for s in reversed(self.samples) if key in s), None)
