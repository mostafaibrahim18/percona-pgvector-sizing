# Sizing a pgvector HNSW build on the Percona Operator for PostgreSQL

A reproducible lab that finds where a pgvector HNSW index build breaks inside a PostgreSQL pod
managed by the [Percona Operator for PostgreSQL](https://docs.percona.com/percona-operator-for-postgresql/3.1.0/),
and which settings survive.

It runs on a local [Kind](https://kind.sigs.k8s.io/) cluster on a single machine, with no cloud account
and no API keys.

## The short version

A parallel HNSW build keeps its graph in shared memory under `/dev/shm`. In a Percona Operator pod,
`/dev/shm` is a memory-backed `emptyDir` with no size limit, mounted only into the `database`
container (`addDevSHM` in the Operator's source). Kubernetes charges that memory to the container's
memory limit.

PostgreSQL reserves the whole shared segment when the build starts, and pgvector sizes it to
`maintenance_work_mem`. So the build is charged the full `maintenance_work_mem` immediately, before it
inserts a single vector.

The lab tested this rule on 11 parallel builds, and it predicted every one correctly:

```
pod memory limit >= shared_buffers + maintenance_work_mem + ~100 MiB
```

Break it and the database container is OOMKilled within 2 to 4 seconds.

## Stack

| Component | Version |
|---|---|
| Percona Operator for PostgreSQL | 3.1.0 |
| PostgreSQL | 18.6 (Percona Distribution for PostgreSQL 18.6.1) |
| pgvector | 0.8.6 (built in, switched on from the custom resource) |
| Kubernetes (Kind node) | 1.37.0 |
| kind | 0.33.0 |
| Dataset | [KShivendu/dbpedia-entities-openai-1M](https://huggingface.co/datasets/KShivendu/dbpedia-entities-openai-1M), 1536-dim OpenAI embeddings, MIT licence |

## Requirements

- Linux or macOS, or Windows with WSL2 (see [docs/windows-wsl2.md](docs/windows-wsl2.md))
- Docker with about 10 GiB of memory available
- `kind`, `kubectl`, `python3` (3.11+), about 15 GB of free disk
- A connection for about 6 GB of downloads (container images and the dataset)

## Run it

### 1. Cluster, Operator and database (about 10 minutes)

```bash
git clone https://github.com/mostafaibrahim18/percona-pgvector-sizing.git
cd percona-pgvector-sizing
chmod +x scripts/*.sh
./scripts/00-prereqs.sh          # checks tools, Docker memory, cgroup v2
./scripts/01-create-cluster.sh   # single-node Kind cluster
./scripts/02-install-operator.sh # Operator 3.1.0 from its release bundle
./scripts/03-deploy-db.sh        # PostgreSQL 18 + pgvector, prints /dev/shm and the pod limit
```

[`manifests/cr.yaml`](manifests/cr.yaml) is the Operator's `deploy/cr.yaml` trimmed to one
instance, with `extensions.pgvector.enabled: true`, a fixed `shared_buffers` of 256MB, backups off
and no pgBouncer.

You don't need to run `CREATE EXTENSION` as a superuser: the Operator creates `vector` in every
database itself.

### 2. Load the embeddings (about 15 minutes)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r lab/requirements.txt
python lab/load_embeddings.py
```

This downloads parquet files from Hugging Face (cached in `data/`) and binary-COPYs 500,000 vectors
into a table named `items` (about 4 GB in PostgreSQL). Change `ROWS` in [`lab.conf`](lab.conf) to load more or fewer.

### 3. Run the build grid (about 1.5 hours)

```bash
./scripts/05-run-grid.sh
```

Each cell sets the pod memory limit in the custom resource, then rebuilds the HNSW index with a given
`maintenance_work_mem` and number of parallel workers, and records the outcome.

**Why two table sizes.** The script copies the first 200,000 of the 500,000 vectors into
`items_200k` and runs the main grid there. Builds that spill to disk get much slower as the table
grows: on the test machine, one spilled 500k build was only 60% done after 25 minutes. Two extra
builds on the full 500k table then confirm the same boundary at scale.

The grid is resumable. Stop it with Ctrl+C and rerun the script: finished cells are skipped.
Builds still running after 20 minutes are cancelled and recorded as `too_slow`.

To watch a build from a second terminal:

```bash
python lab/progress.py
```

### 4. Analyze

```bash
python lab/analyze.py                                   # 200k grid
python lab/analyze.py --csv results/raw/grid-items.csv  # 500k confirmation
```

This writes `results/sizing-table-<table>.md` and charts in `results/charts/`.

### Repeat a build to check timing noise

```bash
TABLE=items_200k python lab/repeat_runs.py --limit 2Gi --mwm 1536MB --workers 2,4 --runs 3
```

### One build by hand

Use a table of at least ~140,000 vectors (see the first gotcha below), such as `items_200k`:

```bash
./scripts/set-pod-limit.sh 2Gi
TABLE=items_200k python lab/build_once.py --mwm 1536MB --workers 4   # survives
TABLE=items_200k python lab/build_once.py --mwm 2GB --workers 4      # OOMKilled
```

## What each build records

Every cell appends a row to `results/raw/grid-<table>.csv`:

| Field | Source |
|---|---|
| `outcome` | `in_memory`, `spilled` (pgvector's "hnsw graph no longer fits into maintenance_work_mem" NOTICE), `too_slow`, or `oomkilled` (container `lastState.terminated.reason`) |
| `build_seconds` | wall-clock time of `CREATE INDEX` |
| `peak_unreclaimable_mib` | peak of `anon + shmem` from the container's `memory.stat`: memory the kernel can't reclaim before an OOM |
| `peak_shmem_mib`, `peak_devshm_mib` | shared memory, and bytes used on `/dev/shm` |
| `peak_current_mib` | `memory.current` (includes page cache, so it sits near the limit even when nothing is wrong) |

Memory is sampled once a second from the container's cgroup v2 files; the full time series for each
cell is in `results/raw/samples/`. After every OOMKill, `kubectl get pod` and the container's
`Last State` are saved to `results/raw/evidence/`.

## Results

200,000 vectors, 1536 dimensions, HNSW defaults (m=16, ef_construction=64), shared_buffers 256MB,
4 parallel workers unless noted:

| Pod limit | Survived (rule says survive) | Killed (rule says kill) |
|---|---|---|
| 1Gi | 512MB: survived, but still running after 20 min | 1GB: OOMKilled in 1.6 s |
| 1536Mi | 1GB: survived, but still running after 20 min | 1536MB: OOMKilled in 1.6 s |
| 2Gi | 1536MB: in memory, 102 s (256MB: spilled, 193 s) | 2GB: OOMKilled in 1.6 s |
| 2Gi, 2 workers | 1536MB: in memory, 71 s (3 repeats: 76 to 110 s) | |
| 3Gi | 2GB: in memory, 106 s | |
| 2Gi, serial (0 workers) | 1536MB: in memory, 164 s | |
| 1Gi, serial (0 workers) | | 1GB: OOMKilled after 69.9 s |

500,000 vectors: `maintenance_work_mem` 4GB was OOMKilled in 3.5 s at 4Gi and built in memory in
208 s at 5Gi.

Full tables: [results/sizing-table-items_200k.md](results/sizing-table-items_200k.md),
[results/sizing-table-items.md](results/sizing-table-items.md).
Settings that held up: [results/cr-snippet-2Gi.yaml](results/cr-snippet-2Gi.yaml).

### What the numbers say

- **Parallel builds fail fast.** The kill comes 2 to 4 seconds in, while PostgreSQL is still
  reserving the `/dev/shm` segment, before any graph exists.
- **Serial builds fail late.** With 0 workers the graph lives in private memory and grows as it
  goes, so a build that's too big runs for a while (70 s here) before it's killed.
- **Parallel costs more memory for the same setting.** At 2Gi and 1536MB the parallel build peaked
  at 1,854 MiB, the serial one at 1,623 MiB, because the serial build only uses what the graph needs.
- **Surviving isn't the same as finishing.** When the build spills, the reserved `/dev/shm` segment
  leaves little room for page cache, and the on-disk phase crawls. At 1Gi and 1536Mi the builds
  survived but were still running after 20 minutes; at 2Gi with 256MB the same kind of spill finished
  in 193 s because there was room left to cache pages.
- **Memory is exact; single-run timings are noisy.** Repeating the 2Gi / 1536MB build three times
  each with 2 and 4 workers (alternating) gave the same peak memory every time (1,852 to 1,858 MiB),
  but build times from 57 s to 125 s. The means were 91 s (2 workers) and 95 s (4 workers): no
  measurable difference between the two worker counts on this machine. Trust the memory numbers;
  compare build times only when the gap is large (spilled vs in memory, or "too slow").
- **To be fast, `maintenance_work_mem` has to hold the whole graph:** about 6.8 KB per 1536-dim
  vector with m=16 (pgvector reported the spill after 38,709 tuples at 256MB), so about 1.3 GB for
  200k and 3.2 GB for 500k.

## Gotchas found along the way

- **A small test table builds serially, so it hides the problem.** PostgreSQL only allows a
  parallel index build when the table's heap is at least `min_parallel_table_scan_size` (8MB by
  default); pgvector then uses all of `max_parallel_maintenance_workers`. A 1536-dim vector is
  stored out of line (TOAST), so the heap holds only about 60 bytes per row: 20,000 rows is a
  1.2 MB heap and builds serially, while 200,000 rows is an 11.5 MB heap and builds in parallel.
  For 1536-dim vectors, parallel builds start at roughly 140,000 rows. Size against your
  production table, or force a parallel build with `ALTER TABLE items SET (parallel_workers = 2)`.
  `lab/build_once.py` prints a note when a build will run serially.

- **`df -h /dev/shm` shows the node's memory (11G here), not the pod's limit.** Anything written
  there still counts against the container's limit.
- **The client error doesn't mention memory.** An OOMKilled build shows up as
  `SSL error: unexpected eof while reading`. Check `kubectl get pod` for restarts and
  `kubectl describe pod` for `Reason: OOMKilled`.
- **Stopping the client doesn't stop the build.** A `CREATE INDEX` keeps running inside PostgreSQL,
  holding its `/dev/shm` segment, after the client disconnects. Terminate the backend
  (`pg_terminate_backend`) before retrying. `lab/build_once.py` does this automatically.
- **You can't `kubectl port-forward` to the `<cluster>-primary` Service.** It has no selector (the
  Operator manages its endpoints). Forward to the primary pod instead:
  [scripts/04-port-forward.sh](scripts/04-port-forward.sh).
- **Changing the pod limit replaces the pod.** `scripts/set-pod-limit.sh` waits for it.

## What this lab doesn't prove

- One node, one dataset (1536-dim OpenAI embeddings), PostgreSQL 18 and pgvector 0.8.6.
- Build times are from one modest machine; compare them to each other, not to a server.
- No replicas, so nothing about a failover during a build.
- Default HNSW parameters only; larger `m` means a bigger graph per vector.
- No recall measurements.

## Repository layout

```
lab.conf                     lab settings (cluster name, namespace, rows); nothing secret
kind/kind-config.yaml        single-node Kind cluster
manifests/cr.yaml            PerconaPGCluster used by the lab
scripts/                     numbered setup scripts, set-pod-limit.sh, 05-run-grid.sh, teardown
lab/                         loader, single build, grid runner, memory monitor, progress, analysis
results/raw/                 grid CSVs, per-build memory samples, OOMKill evidence
results/                     sizing tables, charts, the CR snippet that held up
docs/windows-wsl2.md         Windows setup
```

## Clean up

```bash
./scripts/99-teardown.sh
```

## License

MIT
