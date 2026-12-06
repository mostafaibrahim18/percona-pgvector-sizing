# Sizing a pgvector HNSW build on the Percona Operator for PostgreSQL

A reproducible lab that finds where a pgvector HNSW index build breaks inside a PostgreSQL pod
managed by the [Percona Operator for PostgreSQL](https://docs.percona.com/percona-operator-for-postgresql/3.1.0/),
and which settings survive. It runs on a local [Kind](https://github.com/kubernetes-sigs/kind) cluster on one
machine, with no cloud account and no API keys.

![Lab architecture: scripts and lab code on your machine drive a kind cluster where the Percona Operator manages the primary pod. Inside the container memory limit are the postgres processes, shared_buffers and /dev/shm, which holds the parallel HNSW build segment.](assets/architecture.png)

## Contents

- [The finding](#the-finding)
- [Stack](#stack)
- [Requirements](#requirements)
- [Run it](#run-it)
- [How a build ends](#how-a-build-ends)
- [Results](#results)
- [Settings that held up](#settings-that-held-up)
- [What each build records](#what-each-build-records)
- [Gotchas](#gotchas)
- [What this lab doesn't prove](#what-this-lab-doesnt-prove)
- [Repository layout](#repository-layout)
- [Clean up](#clean-up)

## The finding

A parallel HNSW build keeps its graph in shared memory under `/dev/shm`. In a Percona Operator pod,
`/dev/shm` is a memory-backed `emptyDir` with no size limit, mounted only into the `database`
container (`addDevSHM` in the Operator's source). Kubernetes charges that memory to the container's
memory limit.

pgvector sizes the shared segment at `maintenance_work_mem`, and PostgreSQL reserves the whole
segment when the build starts. So the build is charged the full `maintenance_work_mem` at once,
before it inserts a single vector. The lab tested this rule on 13 parallel builds (11 on 200,000
vectors, 2 on 500,000), including two placed 42 MiB under and 88 MiB over the line, and it
predicted every one:

```
pod memory limit >= shared_buffers + maintenance_work_mem + ~100 MiB
```

Break it and the database container is OOMKilled within a few seconds (1.6 to 3.5 s in the lab).

## Stack

| Component | Version |
|---|---|
| Percona Operator for PostgreSQL | 3.1.0 |
| PostgreSQL | 18.6 (Percona Distribution for PostgreSQL 18.6.1) |
| pgvector | 0.8.6 (in the image, switched on from the custom resource) |
| Kubernetes (Kind node) | 1.37.0 |
| kind | 0.33.0 |
| Dataset | [KShivendu/dbpedia-entities-openai-1M](https://huggingface.co/datasets/KShivendu/dbpedia-entities-openai-1M), 1536-dim OpenAI embeddings, MIT licence |

## Requirements

- Linux or macOS, or Windows with WSL2 (see [docs/windows-wsl2.md](docs/windows-wsl2.md))
- Docker with about 10 GiB of memory available
- `kind`, `kubectl`, `python3` (3.11 or later), and about 15 GB of free disk
- A connection for about 6 GB of downloads (container images and the dataset)

## Run it

Clone the repo first:

```bash
git clone https://github.com/mostafaibrahim18/percona-pgvector-sizing.git
cd percona-pgvector-sizing
```

### 1. Cluster, Operator and database (about 10 minutes)

```bash
chmod +x scripts/*.sh
./scripts/00-prereqs.sh          # checks tools, Docker memory, cgroup v2
./scripts/01-create-cluster.sh   # single-node Kind cluster
./scripts/02-install-operator.sh # Operator 3.1.0 from its release bundle
./scripts/03-deploy-db.sh        # PostgreSQL 18 + pgvector, prints /dev/shm and the pod limit
```

[`manifests/cr.yaml`](manifests/cr.yaml) is the Operator's `deploy/cr.yaml` trimmed to one
instance, with `extensions.pgvector.enabled: true`, a fixed `shared_buffers` of 256MB, backups off
and no pgBouncer. You don't need to run `CREATE EXTENSION`: the Operator creates `vector` in every
database itself.

### 2. Load the embeddings (about 15 minutes)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r lab/requirements.txt
python lab/load_embeddings.py
```

This downloads parquet files from Hugging Face (cached in `data/`) and binary-COPYs 500,000 vectors
into a table named `items` (about 4 GB in PostgreSQL). Change `ROWS` in [`lab.conf`](lab.conf) to
load more or fewer.

### 3. Run the build grid (about 1.5 hours)

```bash
./scripts/05-run-grid.sh
```

Each cell sets the pod memory limit in the custom resource, rebuilds the HNSW index with a given
`maintenance_work_mem` and number of parallel workers, and records the outcome.

The script first copies the first 200,000 vectors into `items_200k` (with `lab/make_subset.py`) and
runs the main grid there. That's just above the size where PostgreSQL switches to parallel builds
for 1536-dim vectors (about 140,000 rows), and it keeps spilled builds from running for hours: on
the test machine, one spilled 500k build was only 60% done after 25 minutes. Two extra builds on
the full 500k table then confirm the same boundary at that size.

The grid is resumable. Stop it with Ctrl+C and rerun the script: finished cells are skipped.
Builds still running after 20 minutes are cancelled and recorded as `too_slow`.

### 4. Analyze

```bash
python lab/analyze.py                                   # 200k grid: sizing table and charts
python lab/analyze.py --csv results/raw/grid-items.csv  # 500k confirmation
python lab/rule_check.py                                # every parallel build against the rule
```

These write `results/sizing-table-<table>.md` and the charts in `results/charts/`.

### Other things you can run

| What | Command |
|---|---|
| One build by hand (use a table of at least ~140,000 vectors) | `./scripts/set-pod-limit.sh 2Gi`<br>`TABLE=items_200k python lab/build_once.py --mwm 1536MB --workers 4` |
| Watch a build from a second terminal | `python lab/progress.py` |
| Repeat a build to check timing noise | `TABLE=items_200k python lab/repeat_runs.py --limit 2Gi --mwm 1536MB --workers 2,4 --runs 3` |
| Connect with psql or a GUI | `./scripts/04-port-forward.sh` (prints the connection command) |

With the 2Gi limit above, `--mwm 1536MB` survives and `--mwm 2GB` is OOMKilled.

## How a build ends

Every build in the lab took one of these paths. The parallel branch is where the sizing rule
applies; the serial branch only happens on small tables.

![Decision flow: a parallel build is OOMKilled fast if its budget is over the limit, survives but spills if the graph doesn't fit in maintenance_work_mem, and builds in memory otherwise; a serial build grows until it finishes or is OOMKilled late](assets/build-outcomes.png)

- **Killed fast.** The budget is over the limit. Parallel builds die 1.6 to 3.5 s in, while
  PostgreSQL is still reserving the `/dev/shm` segment, before any graph exists.
- **Survived, but slow.** The budget fits, but the graph doesn't fit in `maintenance_work_mem`.
  pgvector prints `hnsw graph no longer fits into maintenance_work_mem` and carries on from disk.
  With room left for page cache it finishes (193 s at 2Gi with 256MB); without that room it
  crawls, because the reserved segment stays allocated and every on-disk insert waits on a read.
- **Built in memory.** The budget fits and so does the graph: about 100 s at 200k vectors.
- **Killed late.** A serial build keeps the graph in process memory and grows as it goes, so one
  that's too big runs for a while (69.9 s here) before it's killed.

## Results

200,000 vectors, 1536 dimensions, HNSW defaults (`m = 16`, `ef_construction = 64`),
`shared_buffers` 256MB, 4 parallel workers unless noted:

| Pod limit | Survived (rule says survive) | Killed (rule says kill) |
|---|---|---|
| 1Gi | 512MB: survived, but still running after 20 min | 1GB: OOMKilled in 1.6 s |
| 1536Mi | 1GB: survived, but still running after 20 min | 1536MB: OOMKilled in 1.6 s |
| 2Gi | 1536MB: in memory, 102 s (256MB: spilled, 193 s) | 2GB: OOMKilled in 1.6 s |
| 2Gi, near the line | 1650MB: in memory, 121 s, 42 MiB under the rule | 1780MB: OOMKilled in 1.7 s, 88 MiB over |
| 2Gi, 2 workers | 1536MB: in memory, 71 s (3 repeats: 76 to 110 s) | |
| 3Gi | 2GB: in memory, 106 s | |
| 2Gi, serial (0 workers) | 1536MB: in memory, 164 s | |
| 1Gi, serial (0 workers) | | 1GB: OOMKilled after 69.9 s |

500,000 vectors: `maintenance_work_mem` 4GB was OOMKilled in 3.5 s at 4Gi and built in memory in
208 s at 5Gi.

![Every parallel build plotted as pod memory limit against shared_buffers + maintenance_work_mem + 100 MiB: every OOMKilled build is above the rule line and every survivor below it](results/charts/rule-check.png)

Full tables: [results/sizing-table-items_200k.md](results/sizing-table-items_200k.md) and
[results/sizing-table-items.md](results/sizing-table-items.md). The 200k grid cell by cell:
[results/charts/grid-heatmap-items_200k.png](results/charts/grid-heatmap-items_200k.png).

### What the numbers say

- **Parallel costs more memory for the same setting.** At 2Gi and 1536MB the parallel build peaked
  at 1,854 MiB and the serial one at 1,623 MiB, because the serial build only uses what the graph
  needs.
- **Memory is exact; single-run timings are noisy.** Repeating the 2Gi / 1536MB build three times
  each with 2 and 4 workers gave the same peak memory every time (1,852 to 1,858 MiB) but build
  times from 57 s to 125 s. The means were 91 s (2 workers) and 95 s (4 workers), so there was no
  measurable difference between the two worker counts on this machine. Compare build times only
  when the gap is large.
- **To be fast, `maintenance_work_mem` has to hold the whole graph.** That's about 6.8 KB per
  1536-dim vector at `m = 16` (pgvector reported the spill after 38,708 tuples at 256MB), so about
  1.3 GB for 200k vectors and 3.2 GB for 500k.
- **The rule's headroom is measured, not guessed.** Peaks put the real overhead at about 60 to 65 MiB
  (1,854 MiB at 1536MB, 1,971 MiB at 1650MB), which the rule rounds up to 100 MiB.

## Settings that held up

[`results/cr-snippet-2Gi.yaml`](results/cr-snippet-2Gi.yaml) has the pod settings for 200,000
vectors:

```yaml
spec:
  instances:
    - name: instance1
      resources:
        requests:
          memory: 2Gi
        limits:
          memory: 2Gi        # fits 256 + 1536 + ~100 MiB
  patroni:
    dynamicConfiguration:
      postgresql:
        parameters:
          shared_buffers: 256MB
          max_parallel_maintenance_workers: 2
```

Set `maintenance_work_mem` in the build session, not in the custom resource. Autovacuum falls back
to `maintenance_work_mem`, so a cluster-wide 1.5 GB would let every autovacuum worker use up to
that much inside the same pod:

```sql
SET maintenance_work_mem = '1536MB';
CREATE INDEX items_embedding_hnsw ON items USING hnsw (embedding vector_cosine_ops);
```

These numbers assume the build has the pod to itself. On a busy primary, set the limit a few
hundred MB above what the rule gives. For other table sizes, scale `maintenance_work_mem` with your
row count and size the limit from the rule.

## What each build records

Every cell appends a row to `results/raw/grid-<table>.csv`:

| Field | Source |
|---|---|
| `outcome` | `in_memory`, `spilled` (pgvector's "hnsw graph no longer fits into maintenance_work_mem" notice), `too_slow`, or `oomkilled` (container `lastState.terminated.reason`) |
| `build_seconds` | wall-clock time of `CREATE INDEX` |
| `peak_unreclaimable_mib` | peak of `anon + shmem` from the container's `memory.stat`: memory the kernel can't reclaim before an OOM |
| `peak_shmem_mib`, `peak_devshm_mib` | shared memory, and bytes used on `/dev/shm` |
| `peak_current_mib` | `memory.current`, which includes page cache, so it sits near the limit even when nothing is wrong |

Memory is sampled once a second from the container's cgroup v2 files. The full time series for each
build is in `results/raw/samples/`. After every OOMKill, `kubectl get pod` and the container's
`Last State` are saved to `results/raw/evidence/`.

## Gotchas

- **A small test table builds serially, so it hides the problem.** PostgreSQL only plans a parallel
  index build when the table's heap is at least `min_parallel_table_scan_size` (8MB by default). A
  1536-dim vector is stored out of line (TOAST), so the heap holds only about 60 bytes per row:
  20,000 rows is a 1.2 MB heap and builds serially, while 200,000 rows is an 11.5 MB heap and builds
  in parallel. For 1536-dim vectors, parallel builds start at roughly 140,000 rows. Size against
  your production table, or force a parallel build with
  `ALTER TABLE items SET (parallel_workers = 2)`. `lab/build_once.py` prints a note when a build
  will run serially.
- **`df -h /dev/shm` shows the node's memory (11G here), not the pod's limit.** Anything written
  there still counts against the container's limit.
- **The client error doesn't mention memory.** An OOMKilled build shows up as
  `SSL error: unexpected eof while reading`. Check `kubectl get pod` for restarts and
  `kubectl describe pod` for `Reason: OOMKilled`.
- **Stopping the client doesn't stop the build.** A `CREATE INDEX` keeps running inside PostgreSQL
  after the client disconnects, and still holds its `/dev/shm` segment. Terminate the backend
  (`pg_terminate_backend`) before retrying. `lab/build_once.py` does this for you.
- **You can't `kubectl port-forward` to the `<cluster>-primary` Service.** It has no selector, since
  the Operator manages its endpoints. Forward to the primary pod instead with
  [scripts/04-port-forward.sh](scripts/04-port-forward.sh).
- **Changing the pod limit replaces the pod.** `scripts/set-pod-limit.sh` waits for it.

## What this lab doesn't prove

- One node, one dataset (1536-dim OpenAI embeddings), PostgreSQL 18.6 and pgvector 0.8.6.
- Build times come from one modest machine; compare them to each other, not to a server.
- No replicas, so nothing about a failover during a build.
- Default HNSW parameters only; a larger `m` means a bigger graph per vector.
- The boundary was probed at one limit (2Gi), 42 MiB under and 88 MiB over the line; other limits
  were tested further from it.
- No recall measurements.

## Repository layout

```
lab.conf                  lab settings (cluster name, namespace, rows); nothing secret
kind/kind-config.yaml     single-node Kind cluster
manifests/cr.yaml         PerconaPGCluster used by the lab
scripts/                  numbered setup scripts, the grid, set-pod-limit.sh, port-forward, teardown
lab/                      loader, subset, single build, grid runner, memory monitor, progress, analysis
results/raw/              grid CSVs, per-build memory samples, OOMKill evidence
results/                  sizing tables, charts, the CR snippet that held up
assets/                   diagrams used in this README
docs/windows-wsl2.md      Windows setup
```

## Clean up

```bash
./scripts/99-teardown.sh
```
