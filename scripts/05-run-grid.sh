#!/usr/bin/env bash
# Run the measured build grid used in the article.
#
# Why two table sizes?
#   lab/load_embeddings.py loads 500,000 vectors into `items`.
#   lab/make_subset.py copies the first 200,000 of those same vectors into `items_200k`.
#
#   The main grid runs on items_200k. Builds that spill to disk get much slower as the
#   table grows: on the test machine, one spilled 500k build was still only 60% done after
#   25 minutes, so a full grid at 500k is impractical on a small machine.
#   Two extra builds on the full 500k table then confirm the same memory boundary at scale.
#
# Each grid cell is one HNSW build. Results append to results/raw/grid-<table>.csv,
# so you can stop this script and rerun it: finished cells are skipped.
source "$(dirname "$0")/lib.sh"
cd "$ROOT"
source .venv/bin/activate

log "Creating items_200k (first 200,000 vectors of items)..."
python lab/make_subset.py --rows 200000

# Main grid on 200k vectors. For every pod limit there is one setting the rule of thumb
# says should survive and one it says should be killed:
#   pod limit >= shared_buffers (256MB) + maintenance_work_mem + ~100 MiB
export TABLE=items_200k
python lab/run_grid.py --workers 4 --limits 1Gi    --mwm 512MB,1GB
python lab/run_grid.py --workers 4 --limits 1536Mi --mwm 1GB,1536MB
python lab/run_grid.py --workers 4 --limits 2Gi    --mwm 256MB,1536MB,2GB
python lab/run_grid.py --workers 4 --limits 3Gi    --mwm 2GB

# Serial builds (no parallel workers) keep the graph in private memory that grows during
# the build instead of reserving maintenance_work_mem in /dev/shm up front.
python lab/run_grid.py --workers 0 --limits 2Gi    --mwm 1536MB
python lab/run_grid.py --workers 0 --limits 1Gi    --mwm 1GB

# Confirm the boundary at 500k vectors: same maintenance_work_mem, one limit below the
# rule, one above.
export TABLE=items
python lab/run_grid.py --workers 4 --limits 4Gi --mwm 4GB
python lab/run_grid.py --workers 4 --limits 5Gi --mwm 4GB

ok "Grid finished. Next: python lab/analyze.py"
