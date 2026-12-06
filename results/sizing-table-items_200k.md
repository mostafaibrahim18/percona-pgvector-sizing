# Sizing results

200,000 vectors, 1536 dimensions, HNSW defaults (m=16, ef_construction=64), shared_buffers 256 MiB.


## 4 parallel workers

| pod limit | 256MB | 512MB | 1GB | 1536MB | 1650MB | 1780MB | 2GB |
|---|---|---|---|---|---|---|---|
| 1Gi |  | too slow 1200 s | OOMKilled |  |  |  |  |
| 1536Mi |  |  | too slow 1200 s | OOMKilled |  |  |  |
| 2Gi | spilled 193 s |  |  | in memory 102 s | in memory 121 s | OOMKilled | OOMKilled |
| 3Gi |  |  |  |  |  |  | in memory 106 s |

## 2 parallel workers

| pod limit | 256MB | 512MB | 1GB | 1536MB | 1650MB | 1780MB | 2GB |
|---|---|---|---|---|---|---|---|
| 1Gi |  |  |  |  |  |  |  |
| 1536Mi |  |  |  |  |  |  |  |
| 2Gi |  |  |  | in memory 71 s |  |  |  |
| 3Gi |  |  |  |  |  |  |  |

## 0 parallel workers

| pod limit | 256MB | 512MB | 1GB | 1536MB | 1650MB | 1780MB | 2GB |
|---|---|---|---|---|---|---|---|
| 1Gi |  |  | OOMKilled |  |  |  |  |
| 1536Mi |  |  |  |  |  |  |  |
| 2Gi |  |  |  | in memory 164 s |  |  |  |
| 3Gi |  |  |  |  |  |  |  |

## Fastest setting that survived, per pod limit

Build times are single runs. On the test machine, repeating one build gave 57 to 125 s, so only compare large gaps (in memory vs spilled vs too slow). Memory peaks repeat within a few MiB.

| pod limit | workers | maintenance_work_mem | outcome | build time | peak unreclaimable |
|---|---|---|---|---|---|
| 2Gi | 2 | 1536MB | in memory | 71 s | 1849 MiB |
| 3Gi | 4 | 2GB | in memory | 106 s | 2368 MiB |

## Rule of thumb check (parallel builds)

`pod limit >= shared_buffers + maintenance_work_mem + 100 MiB` predicted 11 of 11 cells correctly.

