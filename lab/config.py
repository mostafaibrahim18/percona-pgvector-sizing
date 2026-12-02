"""Settings shared by every lab script. Reads ../lab.conf; environment variables win."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_conf() -> None:
    conf = ROOT / "lab.conf"
    if not conf.exists():
        return
    for line in conf.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


_load_conf()

NAMESPACE = os.environ.get("NAMESPACE", "postgres-operator")
PG_CLUSTER = os.environ.get("PG_CLUSTER", "cluster1")
LOCAL_PG_PORT = int(os.environ.get("LOCAL_PG_PORT", "15432"))
ROWS = int(os.environ.get("ROWS", "500000"))

DATASET_REPO = "KShivendu/dbpedia-entities-openai-1M"
DIMENSIONS = 1536
# TABLE can point at a subset (see make_subset.py) so the grid runs on fewer rows
TABLE = os.environ.get("TABLE", "items")
INDEX = f"{TABLE}_embedding_hnsw"

DATA_DIR = ROOT / "data"
RESULTS_DIR = ROOT / "results"

# Pod labels set by the Operator
LABEL_CLUSTER = f"postgres-operator.crunchydata.com/cluster={PG_CLUSTER}"
LABEL_PRIMARY = f"{LABEL_CLUSTER},postgres-operator.crunchydata.com/role=primary"
