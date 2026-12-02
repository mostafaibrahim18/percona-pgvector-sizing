"""Turn results/raw/grid.csv into the sizing table and the article charts.

Outputs (<tag> is the table name, e.g. items_200k):
  results/sizing-table-<tag>.md
  results/charts/grid-heatmap-<tag>.png      outcome of every cell
  results/charts/build-time-<tag>.png        build time vs maintenance_work_mem
  results/charts/memory-timeline-<tag>.png   parallel vs serial build memory over time

Usage:
  python lab/analyze.py                                   # 200k grid
  python lab/analyze.py --csv results/raw/grid-items.csv  # 500k confirmation
"""
import argparse
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from config import RESULTS_DIR

# Palette (dataviz skill reference instance): status for outcomes, categorical for series.
STATUS = {"in_memory": "#0aac23", "spilled": "#fbb315", "too_slow": "#f18a59", "oomkilled": "#dc3c3d", "failed": "#dc3c3d"}
LABEL_INK = {"in_memory": "#ffffff", "spilled": "#0b0b0b", "too_slow": "#0b0b0b", "oomkilled": "#ffffff", "failed": "#ffffff"}
SERIES = ["#257de0", "#f47230"]
TEXT, TEXT_2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
OUTCOME_TEXT = {"in_memory": "in memory", "spilled": "spilled", "too_slow": "too slow", "oomkilled": "OOMKilled", "failed": "failed"}

plt.rcParams.update({
    "font.size": 10, "axes.edgecolor": AXIS, "axes.labelcolor": TEXT_2, "xtick.color": TEXT_2,
    "ytick.color": TEXT_2, "axes.spines.top": False, "axes.spines.right": False,
    "figure.facecolor": "#ffffff", "axes.facecolor": "#ffffff", "savefig.dpi": 200,
})


def to_mib(v: str) -> int:
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(MB|GB|Mi|Gi|kB)?\s*", str(v))
    num, unit = float(m.group(1)), (m.group(2) or "MB")
    return int(num * {"kB": 1 / 1024, "MB": 1, "Mi": 1, "GB": 1024, "Gi": 1024}[unit])


def cell_text(r) -> str:
    if r.outcome in ("oomkilled", "failed"):
        return OUTCOME_TEXT[r.outcome]
    if r.outcome == "too_slow":
        return f"too slow\n> {r.build_seconds / 60:.0f} min"
    return f"{OUTCOME_TEXT[r.outcome]}\n{r.build_seconds:.0f} s"


def heatmap(df: pd.DataFrame, path: Path) -> None:
    # One panel per worker count that has enough cells to be worth a grid;
    # single comparison builds are covered by the other charts and the table.
    counts = df.workers.value_counts()
    workers = sorted([w for w in counts.index if counts[w] >= 3] or list(counts.index), reverse=True)
    df = df[df.workers.isin(workers)]
    limits = sorted(df.pod_limit.unique(), key=to_mib)
    mwms = sorted(df.maintenance_work_mem.unique(), key=to_mib)
    fig, axes = plt.subplots(1, len(workers), figsize=(4.2 * len(workers) + 0.6, 0.62 * len(limits) + 1.6),
                             squeeze=False)
    for ax, w in zip(axes[0], workers):
        sub = df[df.workers == w]
        for yi, lim in enumerate(limits):
            for xi, m in enumerate(mwms):
                row = sub[(sub.pod_limit == lim) & (sub.maintenance_work_mem == m)]
                if row.empty:
                    ax.add_patch(plt.Rectangle((xi, yi), 1, 1, fc="#f5f5f5", ec="#ffffff", lw=2))
                    continue
                r = row.iloc[-1]
                ax.add_patch(plt.Rectangle((xi, yi), 1, 1, fc=STATUS[r.outcome], ec="#ffffff", lw=2))
                ax.text(xi + 0.5, yi + 0.5, cell_text(r), ha="center", va="center",
                        fontsize=8, color=LABEL_INK[r.outcome])
        ax.set_xlim(0, len(mwms)); ax.set_ylim(0, len(limits))
        ax.set_xticks([i + 0.5 for i in range(len(mwms))], mwms)
        ax.set_yticks([i + 0.5 for i in range(len(limits))], limits)
        ax.set_xlabel("maintenance_work_mem"); ax.set_ylabel("pod memory limit")
        ax.set_title(f"parallel build ({w} workers)" if w > 0 else "serial build (0 workers)",
                     color=TEXT, fontsize=10, loc="left")
        ax.tick_params(length=0)
        for s in ax.spines.values():
            s.set_visible(False)
    keys = [k for k in ("in_memory", "spilled", "too_slow", "oomkilled") if k in set(df.outcome)]
    names = {"in_memory": "in memory", "spilled": "spilled (slow path)", "too_slow": "survived, too slow", "oomkilled": "OOMKilled"}
    handles = [plt.Rectangle((0, 0), 1, 1, fc=STATUS[k]) for k in keys]
    fig.legend(handles, [names[k] for k in keys], loc="lower center",
               ncol=len(keys), frameon=False, fontsize=9, bbox_to_anchor=(0.5, -0.02))
    rows = int(df.rows.iloc[0])
    fig.suptitle(f"HNSW build outcome, {rows:,} x 1536-dim vectors", x=0.02, ha="left", color=TEXT)
    fig.tight_layout(rect=(0, 0.06, 1, 1))
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)


def build_time(df: pd.DataFrame, path: Path) -> None:
    ok = df[df.outcome.isin(["in_memory", "spilled"])].copy()
    if len(ok) < 3:
        return  # a single point isn't a chart
    ok["mwm_mib"] = ok.maintenance_work_mem.map(to_mib)
    # Only worker counts with a real series; a lone comparison point would suggest a
    # speed difference that repeats didn't confirm (see lab/repeat_runs.py).
    counts = ok.workers.value_counts()
    ok = ok[ok.workers.isin([w for w in counts.index if counts[w] >= 3])]
    if ok.empty:
        return
    fig, ax = plt.subplots(figsize=(6.4, 3.6))
    for color, w in zip(SERIES, sorted(ok.workers.unique(), reverse=True)):
        s = ok[ok.workers == w].groupby("mwm_mib").build_seconds.min().sort_index()
        name = f"{w} workers" if w > 0 else "0 workers (serial)"
        ax.plot(s.index, s.values, color=color, lw=2, marker="o", ms=8, mec="#ffffff", mew=2, label=name)
        ax.annotate(name, (s.index[-1], s.values[-1]), xytext=(6, 0), textcoords="offset points",
                    va="center", fontsize=9, color=TEXT)
    ax.set_xticks(sorted(ok.mwm_mib.unique()),
                  [m for m in sorted(ok.maintenance_work_mem.unique(), key=to_mib)])
    ax.set_xlabel("maintenance_work_mem"); ax.set_ylabel("build time (s)")
    ax.set_ylim(bottom=0); ax.grid(axis="y", color=GRID, lw=0.8); ax.set_axisbelow(True)
    series = sorted(ok.workers.unique(), reverse=True)
    if len(series) > 1:
        ax.legend(frameon=False, fontsize=9)
        ax.set_title("Build time for builds that survived", loc="left", color=TEXT)
    else:
        # One series: the title names it, so no legend or end label
        for t in list(ax.texts):
            t.remove()
        ax.set_title(f"Build time for builds that survived ({series[0]} workers, single runs)",
                     loc="left", color=TEXT)
    fig.tight_layout(); fig.savefig(path, bbox_inches="tight"); plt.close(fig)


def memory_timeline(df: pd.DataFrame, samples_dir: Path, path: Path) -> None:
    """Parallel vs serial at the same limit and maintenance_work_mem, both in memory."""
    ok = df[df.outcome == "in_memory"]
    pairs = ok.groupby(["pod_limit", "maintenance_work_mem"]).workers.nunique()
    pairs = pairs[pairs >= 2]
    if pairs.empty:
        return
    limit, mwm = max(pairs.index, key=lambda k: (to_mib(k[1]), -to_mib(k[0])))
    workers = sorted(ok[(ok.pod_limit == limit) & (ok.maintenance_work_mem == mwm)].workers.unique(), reverse=True)
    fig, axes = plt.subplots(1, len(workers), figsize=(3.6 * len(workers) + 0.8, 3.8), sharey=True, squeeze=False)
    for ax, w in zip(axes[0], workers):
        f = samples_dir / f"{limit}_{mwm}_w{w}.csv"
        if not f.exists():
            continue
        s = pd.read_csv(f).dropna(subset=["shmem", "anon"])
        mib = 1024 * 1024
        ax.plot(s.t, s.shmem / mib, color=SERIES[0], lw=2, label="shared memory (shmem)")
        ax.plot(s.t, s.anon / mib, color=SERIES[1], lw=2, label="process memory (anon)")
        ax.axhline(to_mib(limit), color=TEXT_2, lw=1, ls="--")
        ax.text(s.t.max(), to_mib(limit), f" pod limit {limit}", va="bottom", ha="right", fontsize=8, color=TEXT_2)
        ax.set_title(f"parallel, {w} workers" if w > 0 else "serial, 0 workers", loc="left", fontsize=10, color=TEXT)
        ax.set_xlabel("seconds since build start"); ax.grid(axis="y", color=GRID, lw=0.8); ax.set_axisbelow(True)
    axes[0][0].set_ylabel("MiB"); axes[0][0].set_ylim(bottom=0)
    axes[0][0].legend(frameon=False, fontsize=8, loc="center right")
    fig.suptitle(f"Database container memory during the HNSW build (maintenance_work_mem {mwm}, pod limit {limit})",
                 x=0.01, ha="left", color=TEXT, fontsize=11)
    fig.tight_layout(); fig.savefig(path, bbox_inches="tight"); plt.close(fig)


def sizing_markdown(df: pd.DataFrame, sb: int, headroom: int) -> str:
    rows = int(df.rows.iloc[0])
    out = [f"# Sizing results\n", f"{rows:,} vectors, 1536 dimensions, HNSW defaults (m=16, ef_construction=64), "
           f"shared_buffers {sb} MiB.\n"]
    limits = sorted(df.pod_limit.unique(), key=to_mib)
    mwms = sorted(df.maintenance_work_mem.unique(), key=to_mib)
    for w in sorted(df.workers.unique(), reverse=True):
        sub = df[df.workers == w]
        out.append(f"\n## {w} parallel workers\n")
        out.append("| pod limit | " + " | ".join(mwms) + " |")
        out.append("|---|" + "---|" * len(mwms))
        for lim in limits:
            cells = []
            for m in mwms:
                r = sub[(sub.pod_limit == lim) & (sub.maintenance_work_mem == m)]
                if r.empty:
                    cells.append("")
                    continue
                r = r.iloc[-1]
                cells.append(OUTCOME_TEXT[r.outcome] + ("" if r.outcome in ("oomkilled", "failed")
                                                        else f" {r.build_seconds:.0f} s"))
            out.append(f"| {lim} | " + " | ".join(cells) + " |")

    out.append("\n## Fastest setting that survived, per pod limit\n")
    out.append("Build times are single runs. On the test machine, repeating one build gave 57 to 125 s, "
               "so only compare large gaps (in memory vs spilled vs too slow). Memory peaks repeat within a few MiB.\n")
    out.append("| pod limit | workers | maintenance_work_mem | outcome | build time | peak unreclaimable |")
    out.append("|---|---|---|---|---|---|")
    ok = df[df.outcome.isin(["in_memory", "spilled"])]
    for lim in limits:
        best = ok[ok.pod_limit == lim].sort_values("build_seconds").head(1)
        for r in best.itertuples():
            out.append(f"| {lim} | {r.workers} | {r.maintenance_work_mem} | {OUTCOME_TEXT[r.outcome]} | "
                       f"{r.build_seconds:.0f} s | {r.peak_unreclaimable_mib} MiB |")

    par = df[df.workers > 0].copy()
    if not par.empty:
        par["predicted_ok"] = par.apply(
            lambda r: sb + to_mib(r.maintenance_work_mem) + headroom <= to_mib(r.pod_limit), axis=1)
        par["survived"] = par.outcome.isin(["in_memory", "spilled", "too_slow"])
        hits = int((par.predicted_ok == par.survived).sum())
        out.append(f"\n## Rule of thumb check (parallel builds)\n")
        out.append(f"`pod limit >= shared_buffers + maintenance_work_mem + {headroom} MiB` "
                   f"predicted {hits} of {len(par)} cells correctly.\n")
        misses = par[par.predicted_ok != par.survived]
        for r in misses.itertuples():
            out.append(f"- miss: limit {r.pod_limit}, maintenance_work_mem {r.maintenance_work_mem}: "
                       f"predicted {'survive' if r.predicted_ok else 'kill'}, got {r.outcome}")
    return "\n".join(out) + "\n"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--csv", default=str(RESULTS_DIR / "raw" / "grid-items_200k.csv"))
    p.add_argument("--shared-buffers-mib", type=int, default=256)
    p.add_argument("--headroom-mib", type=int, default=100)
    args = p.parse_args()

    src = Path(args.csv)
    df = pd.read_csv(src)
    df = df.drop_duplicates(subset=["pod_limit", "maintenance_work_mem", "workers"], keep="last")
    charts = RESULTS_DIR / "charts"
    charts.mkdir(parents=True, exist_ok=True)

    tag = src.stem.removeprefix("grid-")          # items_200k, items, ...
    heatmap(df, charts / f"grid-heatmap-{tag}.png")
    build_time(df, charts / f"build-time-{tag}.png")
    memory_timeline(df, src.parent / "samples" / src.stem, charts / f"memory-timeline-{tag}.png")
    md = sizing_markdown(df, args.shared_buffers_mib, args.headroom_mib)
    (RESULTS_DIR / f"sizing-table-{tag}.md").write_text(md)
    print(md)
    print(f"Charts written to {charts}")


if __name__ == "__main__":
    main()
