"""Download a slice of the 1M OpenAI embeddings and bulk-load it with binary COPY.

Usage:  python lab/load_embeddings.py [--rows 200000]
"""
import argparse
import time

import numpy as np
import pyarrow.parquet as pq
from huggingface_hub import hf_hub_download, list_repo_files

from config import DATA_DIR, DATASET_REPO, DIMENSIONS, ROWS, TABLE
from k8s import PortForward, connect


def parquet_files() -> list[str]:
    files = list_repo_files(DATASET_REPO, repo_type="dataset")
    return sorted(f for f in files if f.startswith("data/train-") and f.endswith(".parquet"))


def iter_vectors(rows: int):
    """Yield float32 arrays of shape (n, 1536) until `rows` vectors were produced."""
    left = rows
    for name in parquet_files():
        path = hf_hub_download(DATASET_REPO, name, repo_type="dataset", local_dir=DATA_DIR)
        print(f"  reading {name}")
        for batch in pq.ParquetFile(path).iter_batches(columns=["openai"], batch_size=5000):
            col = batch.column(0)
            vecs = col.flatten().to_numpy(zero_copy_only=False).astype(np.float32)
            vecs = vecs.reshape(-1, DIMENSIONS)[:left]
            yield vecs
            left -= len(vecs)
            if left <= 0:
                return


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=ROWS)
    args = parser.parse_args()

    with PortForward(), connect() as conn:
        print(f"Creating table {TABLE} (id bigint, embedding vector({DIMENSIONS}))")
        conn.execute(f"DROP TABLE IF EXISTS {TABLE}")
        conn.execute(f"CREATE TABLE {TABLE} (id bigint PRIMARY KEY, embedding vector({DIMENSIONS}) NOT NULL)")

        print(f"Loading {args.rows:,} vectors with binary COPY...")
        start, loaded = time.time(), 0
        with conn.cursor() as cur:
            with cur.copy(f"COPY {TABLE} (id, embedding) FROM STDIN WITH (FORMAT BINARY)") as copy:
                copy.set_types(["int8", "vector"])
                for vecs in iter_vectors(args.rows):
                    for v in vecs:
                        copy.write_row((loaded, v))
                        loaded += 1
                    print(f"  {loaded:,} rows ({time.time() - start:.0f}s)")

        conn.execute(f"ANALYZE {TABLE}")
        count = conn.execute(f"SELECT count(*) FROM {TABLE}").fetchone()[0]
        size = conn.execute(f"SELECT pg_size_pretty(pg_total_relation_size('{TABLE}'))").fetchone()[0]
        print(f"Done: {count:,} rows, table size {size}, {time.time() - start:.0f}s")


if __name__ == "__main__":
    main()
