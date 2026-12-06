"""Check the sizing rule against every parallel build, at every table size.

Reads every results/raw/grid-*.csv (the 200k grid and the 500k confirmation builds)
and plots each parallel build as:

  x = pod memory limit
  y = what the rule says the build needs: shared_buffers + maintenance_work_mem + headroom

The diagonal is the rule. Builds below it should survive, builds above it should be killed.

Output:
  results/charts/rule-check.png

Usage:
  python lab/rule_check.py
  python lab/rule_check.py --shared-buffers-mib 256 --headroom-mib 100
"""
import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from analyze import AXIS, GRID, TEXT, TEXT_2, to_mib
from config import RESULTS_DIR

SURVIVED = {"in_memory", "spilled", "too_slow"}
OK, SLOW, KILLED = "#0aac23", "#e09a00", "#dc3c3d"
from matplotlib.lines import Line2D


def load(raw: Path) -> pd.DataFrame:
    frames = []
    for csv in sorted(raw.glob("grid-*.csv")):
        df = pd.read_csv(csv)
        df = df.drop_duplicates(subset=["pod_limit", "maintenance_work_mem", "workers"], keep="last")
        frames.append(df)
    if not frames:
        raise SystemExit(f"no grid-*.csv files in {raw}")
    df = pd.concat(frames, ignore_index=True)
    return df[(df.workers > 0) & (df.outcome != "failed")].copy()   # parallel builds only


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--raw", default=str(RESULTS_DIR / "raw"))
    p.add_argument("--shared-buffers-mib", type=int, default=256)
    p.add_argument("--headroom-mib", type=int, default=100)
    args = p.parse_args()

    df = load(Path(args.raw))
    df["limit"] = df.pod_limit.map(to_mib)
    df["budget"] = args.shared_buffers_mib + df.maintenance_work_mem.map(to_mib) + args.headroom_mib
    df["survived"] = df.outcome.isin(SURVIVED)
    df["predicted"] = df.budget <= df.limit
    df["size"] = df.rows.map(lambda r: f"{int(r) // 1000}k")
    hits = int((df.survived == df.predicted).sum())

    top = max(df.limit.max(), df.budget.max()) * 1.12
    fig, ax = plt.subplots(figsize=(9.8, 5.6))
    ax.fill_between([0, top], [0, top], [top, top], color=KILLED, alpha=0.06, lw=0)
    ax.fill_between([0, top], [0, 0], [0, top], color=OK, alpha=0.06, lw=0)
    ax.plot([0, top], [0, top], color=TEXT_2, lw=1.2, ls=(0, (5, 3)))
    ax.text(top * 0.70, top * 0.70 - top * 0.012, "rule: needs ≤ limit", rotation=45, transform_rotates_text=True,
            rotation_mode="anchor", ha="center", va="top", color=TEXT_2, fontsize=9)
    ax.text(top * 0.06, top * 0.93, "should be killed", color=KILLED, fontsize=9, va="top")
    ax.text(top * 0.95, top * 0.06, "should survive", color=OK, fontsize=9, ha="right")

    df["zone"] = df.outcome.map(lambda o: "killed" if o == "oomkilled" else ("in_memory" if o == "in_memory" else "slow"))
    sizes = sorted(df["size"].unique(), key=lambda s: int(s[:-1]))
    markers = {s: m for s, m in zip(sizes, ["o", "s", "D", "^"])}
    style = {  # zone -> (face, edge)
        "in_memory": (OK, "white"),
        "slow": ("white", SLOW),
        "killed": (KILLED, "white"),
    }
    for (size, zone), g in df.groupby(["size", "zone"]):
        g = g.groupby(["limit", "budget"]).size().reset_index(name="n")
        face, edge = style[zone]
        ax.scatter(g.limit, g.budget, s=75, marker=markers[size], facecolors=face, edgecolors=edge,
                   linewidths=2.0 if zone == "slow" else 1.2, zorder=3)
        for r in g.itertuples():
            if r.n > 1 and zone != "in_memory":
                ax.annotate(f"\u00d7{r.n}", (r.limit, r.budget), xytext=(-20, -4), textcoords="offset points",
                            fontsize=8, color=TEXT_2)

    # the tightest clean pass: how much room the rule left
    clean = df[df.zone == "in_memory"].assign(spare=lambda d: d.limit - d.budget).sort_values("spare")
    if len(clean):
        r = clean.iloc[0]
        n = int(((clean.limit == r.limit) & (clean.budget == r.budget)).sum())
        note = (f"\u00d7{n} builds, " if n > 1 else "") + f"{int(r.spare)} MiB spare"
        ax.annotate(note, (r.limit, r.budget), xytext=(16, -18), textcoords="offset points",
                    fontsize=8, color=TEXT_2, arrowprops=dict(arrowstyle="-", color=AXIS, lw=0.8))

    outcome_handles = [
        Line2D([], [], marker="o", ls="", markerfacecolor=OK, markeredgecolor=OK, markersize=8, label="Built in memory"),
        Line2D([], [], marker="o", ls="", markerfacecolor="white", markeredgecolor=SLOW, markeredgewidth=2, markersize=8,
               label="Survived, but slow\n(spilled, or still running\nafter 20 min)"),
        Line2D([], [], marker="o", ls="", markerfacecolor=KILLED, markeredgecolor=KILLED, markersize=8, label="OOMKilled"),
    ]
    size_handles = [Line2D([], [], marker=markers[s], ls="", markerfacecolor=TEXT_2, markeredgecolor=TEXT_2, markersize=7,
                           label=f"{s} vectors") for s in sizes]
    common = dict(loc="upper left", frameon=False, fontsize=9, title_fontsize=9.5, alignment="left",
                  labelspacing=0.9, handletextpad=0.6, borderaxespad=0)
    leg1 = ax.legend(handles=outcome_handles, title="Outcome", bbox_to_anchor=(1.04, 1.0), **common)
    leg1.get_title().set_fontweight("bold")
    ax.add_artist(leg1)
    leg2 = ax.legend(handles=size_handles, title="Table size", bbox_to_anchor=(1.04, 0.50), **common)
    leg2.get_title().set_fontweight("bold")

    ticks = sorted(set(df.limit))
    ax.set_xticks(ticks, [f"{t / 1024:g} GiB" for t in ticks])
    ax.set_yticks(ticks, [f"{t / 1024:g} GiB" for t in ticks])
    ax.set_xlim(0, top); ax.set_ylim(0, top)
    ax.grid(color=GRID, lw=0.8); ax.set_axisbelow(True)
    ax.set_xlabel("pod memory limit")
    ax.set_ylabel(f"shared_buffers + maintenance_work_mem + {args.headroom_mib} MiB")
    ax.spines["left"].set_color(AXIS); ax.spines["bottom"].set_color(AXIS)
    ax.set_title(f"The rule against every parallel build: {hits} of {len(df)} on the predicted side",
                 loc="left", color=TEXT, fontsize=11)
    fig.subplots_adjust(left=0.09, right=0.74, top=0.92, bottom=0.11)

    out = RESULTS_DIR / "charts" / "rule-check.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, bbox_inches="tight", bbox_extra_artists=[leg1, leg2], pad_inches=0.2)
    print(f"{hits} of {len(df)} parallel builds on the predicted side")
    print(f"Chart written to {out}")


if __name__ == "__main__":
    main()
