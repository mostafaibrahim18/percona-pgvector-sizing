# Sizing results

500,000 vectors, 1536 dimensions, HNSW defaults (m=16, ef_construction=64), shared_buffers 256 MiB.


## 4 parallel workers

| pod limit | 4GB |
|---|---|
| 4Gi | OOMKilled |
| 5Gi | in memory 208 s |

## Fastest setting that survived, per pod limit

Build times are single runs. On the test machine, repeating one build gave 57 to 125 s, so only compare large gaps (in memory vs spilled vs too slow). Memory peaks repeat within a few MiB.

| pod limit | workers | maintenance_work_mem | outcome | build time | peak unreclaimable |
|---|---|---|---|---|---|
| 5Gi | 4 | 4GB | in memory | 208 s | 4415 MiB |

## Rule of thumb check (parallel builds)

`pod limit >= shared_buffers + maintenance_work_mem + 100 MiB` predicted 2 of 2 cells correctly.

