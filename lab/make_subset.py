"""Copy the first N rows of `items` into their own table, so a grid can run on fewer rows
without downloading or loading anything again.

Usage:  python lab/make_subset.py --rows 200000      # creates items_200k
Then:   TABLE=items_200k python lab/run_grid.py ...
"""
import argparse

from k8s import PortForward, connect, terminate_stray_builds


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--rows", type=int, default=200000)
    p.add_argument("--force", action="store_true", help="recreate the table even if it exists")
    args = p.parse_args()
    name = f"items_{args.rows // 1000}k"

    terminate_stray_builds()
    with PortForward(), connect() as conn:
        exists = conn.execute("SELECT to_regclass(%s) IS NOT NULL", (name,)).fetchone()[0]
        if exists and not args.force:
            count = conn.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
            if count == args.rows:
                print(f"{name} already exists with {count:,} rows, skipping (use --force to recreate)")
                return
        conn.execute(f"DROP TABLE IF EXISTS {name}")
        # DDL can't take bind parameters; args.rows is an int, so inlining it is safe
        conn.execute(f"CREATE TABLE {name} AS SELECT id, embedding FROM items WHERE id < {int(args.rows)} ORDER BY id")
        conn.execute(f"ALTER TABLE {name} ADD PRIMARY KEY (id)")
        conn.execute(f"ANALYZE {name}")
        count = conn.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
        size = conn.execute(f"SELECT pg_size_pretty(pg_total_relation_size('{name}'))").fetchone()[0]
    print(f"Created {name}: {count:,} rows, {size}")


if __name__ == "__main__":
    main()
