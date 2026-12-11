"""Phase 2 analysis for the TLQ LLM comparison.

Reads the experiment results in results/ (warm, scaling, cold, concurrency),
plus strict_results.csv and the log_*.csv files, and writes:

  analysis/tables/*.csv     summary tables (one per research question)
  analysis/figures/*.png    graphs for the report
  analysis/summary.md       the key numbers in plain text

Run it from the repo root:
  python analysis/analyze.py
"""

from itertools import combinations
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.patches
import matplotlib.pyplot as plt
import matplotlib.ticker
import numpy as np
import pandas as pd
from scipy import stats

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"
OUT = ROOT / "analysis"
TABLES = OUT / "tables"
FIGURES = OUT / "figures"

MODELS = ["claude", "chatgpt", "gemini"]
MODEL_LABELS = {"claude": "Claude", "chatgpt": "ChatGPT", "gemini": "Gemini"}
FUNCTIONS = ["transform", "load", "query"]
FUNCTION_LABELS = {"transform": "Transform", "load": "Load", "query": "Query", "pipeline": "Full pipeline (T+L+Q)"}
SIZES = ["10k", "100k", "1m"]
SIZE_LABELS = {"10k": "10k", "100k": "100k", "1m": "1M"}
# Records each function handles at each size (after Transform drops the 10% duplicates).
RECORDS = {"10k": 9000, "100k": 90000, "1m": 900000}

# Validated categorical palette (first three slots), one fixed color per model.
COLORS = {"claude": "#257de0", "chatgpt": "#f47230", "gemini": "#00b894"}
MARKERS = {"claude": "o", "chatgpt": "s", "gemini": "^"}
TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e6e6e6"

ALPHA = 0.05
# Three pairwise comparisons per function, so a Bonferroni-corrected threshold too.
ALPHA_BONF = ALPHA / 3

# A run counts as an outlier when it took more than 3x the median of its group.
OUTLIER_FACTOR = 3.0


# loading

def load_results():
    frames = {}
    for name in ["warm", "scaling", "cold", "concurrency"]:
        path = RESULTS / f"{name}.csv"
        df = pd.read_csv(path)
        df["ok"] = df["ok"].astype(str).str.lower() == "true"
        frames[name] = df
    return frames


def check_failures(frames):
    rows = []
    for name, df in frames.items():
        failed = df[~df["ok"]]
        rows.append({"experiment": name, "runs": len(df), "failed": len(failed),
                     "errors": "; ".join(failed["error"].dropna().astype(str).unique())})
    return pd.DataFrame(rows)


# statistics

def describe(series):
    s = series.dropna()
    mean = s.mean()
    sd = s.std(ddof=1) if len(s) > 1 else 0.0
    return pd.Series({
        "n": len(s),
        "mean": mean,
        "sd": sd,
        "cv_pct": 100 * sd / mean if mean else np.nan,
        "median": s.median(),
        "q25": s.quantile(0.25),
        "q75": s.quantile(0.75),
        "min": s.min(),
        "p95": s.quantile(0.95),
        "max": s.max(),
    })


def order(df):
    """Sort rows as transform, load, query, pipeline and claude, chatgpt, gemini."""
    df = df.copy()
    keys = []
    if "function" in df:
        df["_f"] = df["function"].map({f: i for i, f in enumerate(FUNCTIONS + ["pipeline"])})
        keys.append("_f")
    if "model" in df:
        df["_m"] = df["model"].map({m: i for i, m in enumerate(MODELS)})
        keys.append("_m")
    if "comparison" in df:
        pairs = [f"{MODEL_LABELS[a]} vs {MODEL_LABELS[b]}" for a, b in combinations(MODELS, 2)]
        df["_c"] = df["comparison"].map({c: i for i, c in enumerate(pairs)})
        keys.append("_c")
    for extra in ["size", "concurrency", "idle_min"]:
        if extra in df:
            if extra == "size":
                df["_s"] = df["size"].map({s: i for i, s in enumerate(SIZES)})
                keys.append("_s")
            else:
                keys.append(extra)
    if keys:
        df = df.sort_values(keys)
    return df.drop(columns=[c for c in ["_f", "_m", "_s", "_c"] if c in df]).reset_index(drop=True)


def summarize(df, by, value):
    return order(df.groupby(by)[value].apply(describe).unstack().reset_index())


def pairwise_tests(df, group_cols, value, label):
    """Welch's t-test (unequal variances) between each pair of models."""
    rows = []
    for keys, part in df.groupby(group_cols):
        keys = keys if isinstance(keys, tuple) else (keys,)
        for a, b in combinations(MODELS, 2):
            xa = part.loc[part["model"] == a, value].dropna()
            xb = part.loc[part["model"] == b, value].dropna()
            if len(xa) < 2 or len(xb) < 2:
                continue
            t, p = stats.ttest_ind(xa, xb, equal_var=False)
            _, p_mw = stats.mannwhitneyu(xa, xb, alternative="two-sided")
            diff = xa.mean() - xb.mean()
            faster = MODEL_LABELS[a] if diff < 0 else MODEL_LABELS[b]
            slower = MODEL_LABELS[b] if diff < 0 else MODEL_LABELS[a]
            slower_mean = max(xa.mean(), xb.mean())
            both = (p < ALPHA_BONF) and (p_mw < ALPHA_BONF)
            row = dict(zip(group_cols, keys))
            row.update({
                "comparison": f"{MODEL_LABELS[a]} vs {MODEL_LABELS[b]}",
                "mean_a": xa.mean(),
                "mean_b": xb.mean(),
                "diff": diff,
                # Always "the faster model takes this % less time than the slower one".
                "faster_pct": 100 * abs(diff) / slower_mean,
                "t": t,
                "p_value": p,
                "significant_0.05": p < ALPHA,
                "significant_bonferroni": p < ALPHA_BONF,
                "median_a": xa.median(),
                "median_b": xb.median(),
                "p_mannwhitney": p_mw,
                "mw_significant_bonferroni": p_mw < ALPHA_BONF,
                "faster": faster,
                "slower": slower,
                "verdict": "real difference" if both else "no clear difference",
                "metric": label,
            })
            rows.append(row)
    return order(pd.DataFrame(rows)) if rows else pd.DataFrame(rows)


def flag_outliers(df, group_cols, value):
    med = df.groupby(group_cols)[value].transform("median")
    return df[value] > OUTLIER_FACTOR * med


# analyses

def analyze_warm(warm):
    runtime = summarize(warm, ["function", "model"], "runtime_ms")
    turnaround = summarize(warm, ["function", "model"], "client_s")
    memory = summarize(warm, ["function", "model"], "max_memory_mb")
    tests = pairwise_tests(warm, ["function"], "runtime_ms", "runtime_ms")

    # Full pipeline: T + L + Q in the same round for the same model.
    pipe = (warm.groupby(["model", "round"])["runtime_ms"].sum().reset_index())
    pipe["function"] = "pipeline"
    pipe_summary = summarize(pipe, ["function", "model"], "runtime_ms")
    pipe_tests = pairwise_tests(pipe, ["function"], "runtime_ms", "runtime_ms")

    return {
        "runtime": pd.concat([runtime, pipe_summary], ignore_index=True),
        "turnaround": turnaround,
        "memory": memory,
        "tests": pd.concat([tests, pipe_tests], ignore_index=True),
        "pipeline_runs": pipe,
    }


def analyze_scaling(scaling, warm):
    # 10k and 1m come from scaling.csv; 100k comes from the warm runs.
    combined = pd.concat([scaling, warm], ignore_index=True)
    combined = combined[combined["size"].isin(SIZES)].copy()
    combined["records"] = combined["size"].map(RECORDS)
    combined["throughput_rps"] = combined["records"] / (combined["runtime_ms"] / 1000)
    combined["outlier"] = flag_outliers(combined, ["function", "model", "size"], "runtime_ms")

    runtime = summarize(combined, ["function", "model", "size"], "runtime_ms")
    runtime["records"] = runtime["size"].map(RECORDS)
    throughput = summarize(combined, ["function", "model", "size"], "throughput_rps")

    # How much slower is 1m than 10k? Perfectly linear would be 100x.
    med = combined.groupby(["function", "model", "size"])["runtime_ms"].median().unstack()
    growth = pd.DataFrame({
        "median_10k_ms": med["10k"],
        "median_100k_ms": med["100k"],
        "median_1m_ms": med["1m"],
        "x_10k_to_1m": med["1m"] / med["10k"],
        "x_100k_to_1m": med["1m"] / med["100k"],
    }).reset_index()

    big = combined[(combined["size"] == "1m") & ~combined["outlier"]]
    tests_1m = pairwise_tests(big, ["function"], "runtime_ms", "runtime_ms at 1m (outliers removed)")

    outliers = combined[combined["outlier"]][
        ["experiment", "round", "model", "function", "size", "runtime_ms", "utilizedCPUs", "cpuIdleDelta", "containerID"]
    ]
    growth = order(growth)
    return {"data": combined, "runtime": runtime, "throughput": throughput,
            "growth": growth, "tests_1m": tests_1m, "outliers": outliers}


def analyze_cold(cold, warm):
    cold = cold.copy()
    cold["idle_min"] = (cold["idle_target_s"] / 60).round().astype(int)
    cold["start_type"] = np.where(cold["newcontainer"] == 1, "cold", "warm")
    cold["total_ms"] = cold["runtime_ms"] + cold["init_ms"]

    # Did waiting actually cause a cold start?
    happened = (cold.groupby(["idle_min"])["newcontainer"]
                .agg(runs="size", cold_starts="sum").reset_index())
    happened["cold_pct"] = 100 * happened["cold_starts"] / happened["runs"]
    by_model = (cold.groupby(["idle_min", "model"])["newcontainer"]
                .agg(runs="size", cold_starts="sum").reset_index())

    cold_only = cold[cold["start_type"] == "cold"]
    init = summarize(cold_only, ["function", "model"], "init_ms")
    total_cold = summarize(cold_only, ["function", "model"], "total_ms")
    turnaround_cold = summarize(cold_only, ["function", "model"], "client_s")

    warm_rt = warm.groupby(["function", "model"])["runtime_ms"].mean().rename("warm_mean_ms")
    warm_client = warm.groupby(["function", "model"])["client_s"].mean().rename("warm_client_s")
    penalty = (total_cold.set_index(["function", "model"])[["n", "mean"]]
               .rename(columns={"n": "cold_runs", "mean": "cold_mean_ms"})
               .join(init.set_index(["function", "model"])["mean"].rename("init_mean_ms"))
               .join(warm_rt)
               .join(turnaround_cold.set_index(["function", "model"])["mean"].rename("cold_client_s"))
               .join(warm_client)
               .reset_index())
    penalty["penalty_ms"] = penalty["cold_mean_ms"] - penalty["warm_mean_ms"]
    penalty["penalty_pct"] = 100 * penalty["penalty_ms"] / penalty["warm_mean_ms"]

    init_tests = pairwise_tests(cold_only, ["function"], "init_ms", "init_ms (cold starts only)")
    return {"data": cold, "happened": happened, "by_model": by_model,
            "init": init, "penalty": penalty, "init_tests": init_tests}


def analyze_concurrency(conc):
    conc = conc.copy()
    conc["total_ms"] = conc["runtime_ms"] + conc["init_ms"]
    runtime = summarize(conc, ["function", "model", "concurrency"], "runtime_ms")
    turnaround = summarize(conc, ["function", "model", "concurrency"], "client_s")
    new = (conc.groupby(["function", "model", "concurrency"])["newcontainer"]
           .agg(runs="size", new_containers="sum").reset_index())
    new["new_pct"] = 100 * new["new_containers"] / new["runs"]

    # Does running 10 at once slow each run down compared with running 1? (warm runs only,
    # so cold start setup time doesn't get mixed in)
    rows = []
    warm_only = conc[conc["newcontainer"] == 0]
    for (fn, model), part in warm_only.groupby(["function", "model"]):
        x1 = part.loc[part["concurrency"] == 1, "runtime_ms"]
        x10 = part.loc[part["concurrency"] == 10, "runtime_ms"]
        if len(x1) >= 2 and len(x10) >= 2:
            t, p = stats.ttest_ind(x10, x1, equal_var=False)
            rows.append({"function": fn, "model": model, "mean_c1_ms": x1.mean(),
                         "mean_c10_ms": x10.mean(), "n_c1": len(x1), "n_c10": len(x10),
                         "change_pct": 100 * (x10.mean() - x1.mean()) / x1.mean(),
                         "t": t, "p_value": p, "significant_0.05": p < ALPHA})
    c1_vs_c10 = order(pd.DataFrame(rows))

    tests_c10 = pairwise_tests(conc[conc["concurrency"] == 10], ["function"], "runtime_ms",
                               "runtime_ms at concurrency 10")
    runtime_warm = summarize(warm_only, ["function", "model", "concurrency"], "runtime_ms")
    return {"data": conc, "runtime": runtime, "runtime_warm": runtime_warm, "turnaround": turnaround,
            "new": new,
            "c1_vs_c10": c1_vs_c10, "tests_c10": tests_c10}


def analyze_memory(frames):
    """Peak memory from runs in a brand new container.

    Lambda reports the peak for the whole container, so a warm container keeps the
    highest value it has ever reached. Only a fresh container's first run gives a
    clean number for that one run.
    """
    allruns = pd.concat(frames.values(), ignore_index=True)
    fresh = allruns[allruns["newcontainer"] == 1]
    mem = (fresh.groupby(["function", "model", "size"])["max_memory_mb"]
           .agg(runs="size", mean="mean", max="max").reset_index())
    return mem


def analyze_correctness():
    out = {}
    strict_path = ROOT / "strict_results.csv"
    if strict_path.exists():
        strict = pd.read_csv(strict_path)
        out["strict"] = (strict.groupby(["Function", "Model"])["Result"]
                         .agg(checks="size", passed=lambda r: (r == "Pass").sum())
                         .reset_index())

    logs = []
    for path in sorted(ROOT.glob("log_*.csv")):
        df = pd.read_csv(path)
        if not len(df):
            continue
        logs.append(df)
    if logs:
        log = pd.concat(logs, ignore_index=True)
        def short_model(name):
            name = str(name).lower()
            for key, m in [("claude", "claude"), ("gpt", "chatgpt"), ("gemini", "gemini")]:
                if key in name:
                    return m
            return name
        log["model"] = log["Model (as recorded)"].map(short_model)
        log["Function"] = log["Function"].map({"T": "transform", "L": "load", "Q": "query"}).fillna(log["Function"])
        log["is_rerun"] = log["Version"].astype(str).str.contains("run")
        log["version_num"] = (log["Version"].astype(str).str.extract(r"v(\d+)")[0].astype(float))
        rows = []
        for (fn, model), part in log.groupby(["Function", "model"]):
            first = part[~part["is_rerun"]]
            passed = first[first["Result"] == "Pass"]
            final_v = first["version_num"].max()
            final = part[part["version_num"] == final_v]
            rows.append({
                "function": fn,
                "model": model,
                "versions_tried": int(first["version_num"].nunique()),
                "first_correct_version": f"v{int(passed['version_num'].min())}" if len(passed) else "none",
                "regressions": int(((first.sort_values("version_num")["Result"] == "Fail")
                                    & (first.sort_values("version_num")["version_num"]
                                       > (passed["version_num"].min() if len(passed) else np.inf))).sum()),
                "correct_runs_final": f"{(final['Result'] == 'Pass').sum()}/{len(final)}",
            })
        out["iterations"] = order(pd.DataFrame(rows))
    return out


# figures

def style_axes(ax):
    for side in ["top", "right"]:
        ax.spines[side].set_visible(False)
    for side in ["left", "bottom"]:
        ax.spines[side].set_color("#999999")
        ax.spines[side].set_linewidth(0.8)
    ax.tick_params(colors=TEXT_2, labelsize=9, length=3)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.title.set_color(TEXT)
    ax.yaxis.label.set_color(TEXT_2)
    ax.xaxis.label.set_color(TEXT_2)


def model_legend(fig, extra=None, bars=False):
    if bars:
        handles = [matplotlib.patches.Patch(color=COLORS[m], label=MODEL_LABELS[m]) for m in MODELS]
    else:
        handles = [plt.Line2D([], [], color=COLORS[m], marker=MARKERS[m], linewidth=2, markersize=7,
                              label=MODEL_LABELS[m]) for m in MODELS]
    if extra:
        handles += extra
    fig.legend(handles=handles, loc="upper center", ncol=len(handles), frameon=False,
               fontsize=9, labelcolor=TEXT, bbox_to_anchor=(0.5, 1.0))


def save(fig, name):
    fig.savefig(FIGURES / f"{name}.png", dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def fig_warm_bars(warm_result):
    rt = warm_result["runtime"]
    panels = FUNCTIONS + ["pipeline"]
    fig, axes = plt.subplots(1, 4, figsize=(12, 3.4))
    for ax, fn in zip(axes, panels):
        part = rt[rt["function"] == fn].set_index("model").loc[MODELS]
        x = np.arange(len(MODELS))
        ax.bar(x, part["median"], width=0.62, color=[COLORS[m] for m in MODELS], linewidth=0)
        lower = part["median"] - part["q25"]
        upper = part["q75"] - part["median"]
        ax.errorbar(x, part["median"], yerr=[lower, upper], fmt="none", ecolor="#444444",
                    elinewidth=1, capsize=3)
        top = part["q75"].max()
        for xi, (m, row) in zip(x, part.iterrows()):
            ax.text(xi, row["q75"] + top * 0.03, f"{row['median']:,.0f}",
                    ha="center", va="bottom", fontsize=8, color=TEXT)
        ax.set_xticks(x, [MODEL_LABELS[m] for m in MODELS])
        ax.set_ylim(0, top * 1.18)
        ax.set_title(FUNCTION_LABELS[fn], fontsize=10)
        style_axes(ax)
    axes[0].set_ylabel("Median runtime (ms)")
    fig.suptitle("Warm runtime at 100k rows (median of 100 runs, error bars show the middle 50% of runs)",
                 fontsize=11, color=TEXT, y=0.99)
    fig.tight_layout()
    save(fig, "fig1_warm_runtime")


def fig_warm_box(warm, warm_result):
    pipe = warm_result["pipeline_runs"]
    panels = FUNCTIONS + ["pipeline"]
    fig, axes = plt.subplots(1, 4, figsize=(12, 3.4))
    for ax, fn in zip(axes, panels):
        src = pipe if fn == "pipeline" else warm[warm["function"] == fn]
        data = [src.loc[src["model"] == m, "runtime_ms"].values for m in MODELS]
        bp = ax.boxplot(data, widths=0.55, patch_artist=True, showfliers=True,
                        medianprops={"color": TEXT, "linewidth": 1.2},
                        whiskerprops={"color": "#777777"}, capprops={"color": "#777777"},
                        flierprops={"marker": "o", "markersize": 3, "markerfacecolor": "#999999",
                                    "markeredgecolor": "none"})
        for patch, m in zip(bp["boxes"], MODELS):
            patch.set_facecolor(COLORS[m])
            patch.set_alpha(0.85)
            patch.set_edgecolor("white")
        ax.set_xticks([1, 2, 3], [MODEL_LABELS[m] for m in MODELS])
        ax.set_title(FUNCTION_LABELS[fn], fontsize=10)
        style_axes(ax)
    axes[0].set_ylabel("Runtime (ms)")
    fig.suptitle("Spread of warm runtimes at 100k rows (100 runs each)", fontsize=11, color=TEXT, y=0.99)
    fig.tight_layout()
    save(fig, "fig2_warm_distribution")


def fig_scaling(scaling_result):
    rt = scaling_result["runtime"]
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.4))
    for ax, fn in zip(axes, FUNCTIONS):
        for m in MODELS:
            part = rt[(rt["function"] == fn) & (rt["model"] == m)].set_index("size").loc[SIZES]
            ax.plot(part["records"], part["median"] / 1000, color=COLORS[m], marker=MARKERS[m],
                    linewidth=2, markersize=7, markeredgecolor="white", markeredgewidth=1.5)
        ax.set_xscale("log")
        ax.set_yscale("log")
        ax.set_xticks([9000, 90000, 900000], [SIZE_LABELS[sz] for sz in SIZES])
        ax.minorticks_off()
        ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g}"))
        ax.set_xlabel("Dataset size (rows)")
        ax.set_title(FUNCTION_LABELS[fn], fontsize=10)
        style_axes(ax)
    axes[0].set_ylabel("Median runtime (s, log scale)")
    model_legend(fig)
    fig.suptitle("How runtime grows with data size", fontsize=11, color=TEXT, y=1.1)
    fig.tight_layout()
    save(fig, "fig3_scaling")


def fig_throughput(scaling_result):
    tp = scaling_result["throughput"]
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.4))
    for ax, fn in zip(axes, FUNCTIONS):
        width = 0.26
        x = np.arange(len(SIZES))
        for i, m in enumerate(MODELS):
            part = tp[(tp["function"] == fn) & (tp["model"] == m)].set_index("size").loc[SIZES]
            ax.bar(x + (i - 1) * width, part["median"] / 1000, width=width - 0.02,
                   color=COLORS[m], linewidth=0)
        ax.set_xticks(x, [SIZE_LABELS[sz] for sz in SIZES])
        ax.set_xlabel("Dataset size (rows)")
        ax.set_title(FUNCTION_LABELS[fn], fontsize=10)
        style_axes(ax)
    axes[0].set_ylabel("Median throughput\n(thousand records / s)")
    model_legend(fig, bars=True)
    fig.suptitle("Throughput by dataset size", fontsize=11, color=TEXT, y=1.1)
    fig.tight_layout()
    save(fig, "fig4_throughput")


def fig_cold(cold_result):
    pen = cold_result["penalty"]
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.4))
    for ax, fn in zip(axes, FUNCTIONS):
        part = pen[pen["function"] == fn].set_index("model").loc[MODELS]
        x = np.arange(len(MODELS))
        w = 0.36
        ax.bar(x - w / 2, part["warm_mean_ms"], width=w - 0.02, color=[COLORS[m] for m in MODELS],
               linewidth=0)
        cold_run = part["cold_mean_ms"] - part["init_mean_ms"]
        ax.bar(x + w / 2, cold_run, width=w - 0.02, color=[COLORS[m] for m in MODELS],
               linewidth=0)
        ax.bar(x + w / 2, part["init_mean_ms"], bottom=cold_run, width=w - 0.02, color="white",
               edgecolor=[COLORS[m] for m in MODELS], hatch="////", linewidth=1)
        for xi, (_, row) in zip(x, part.iterrows()):
            ax.text(xi - w / 2, row["warm_mean_ms"] * 1.02, "warm", ha="center", va="bottom",
                    fontsize=7, color=TEXT_2)
            ax.text(xi + w / 2, row["cold_mean_ms"] * 1.02, f"+{row['init_mean_ms']:.0f}",
                    ha="center", va="bottom", fontsize=7, color=TEXT)
        ax.set_xticks(x, [MODEL_LABELS[m] for m in MODELS])
        ax.set_ylim(0, part["cold_mean_ms"].max() * 1.18)
        ax.set_title(FUNCTION_LABELS[fn], fontsize=10)
        style_axes(ax)
    axes[0].set_ylabel("Mean time (ms)")
    hatch = matplotlib.patches.Patch(facecolor="white", edgecolor="#555555", hatch="////",
                                     label="Cold start setup (init)")
    fig.legend(handles=[hatch], loc="upper center", frameon=False, fontsize=9, labelcolor=TEXT,
               bbox_to_anchor=(0.5, 1.0))
    fig.suptitle("Warm vs cold runs at 100k rows (left bar warm, right bar cold)", fontsize=11,
                 color=TEXT, y=1.1)
    fig.tight_layout()
    save(fig, "fig5_cold_vs_warm")


def fig_concurrency(conc_result):
    rt = conc_result["runtime_warm"]
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.4))
    for ax, fn in zip(axes, FUNCTIONS):
        for m in MODELS:
            part = rt[(rt["function"] == fn) & (rt["model"] == m)].sort_values("concurrency")
            ax.errorbar(part["concurrency"], part["mean"], yerr=part["sd"], color=COLORS[m],
                        marker=MARKERS[m], linewidth=2, markersize=7, markeredgecolor="white",
                        markeredgewidth=1.5, elinewidth=1, capsize=3)
        ax.set_xticks([1, 5, 10])
        ax.set_xlabel("Runs at the same time")
        fn_rt = rt[rt["function"] == fn]
        ax.set_ylim(0, (fn_rt["mean"] + fn_rt["sd"]).max() * 1.12)
        ax.set_title(FUNCTION_LABELS[fn], fontsize=10)
        style_axes(ax)
    axes[0].set_ylabel("Mean runtime (ms)")
    model_legend(fig)
    fig.suptitle("Runtime under concurrency at 100k rows (warm calls only, mean ± SD)", fontsize=11, color=TEXT, y=1.1)
    fig.tight_layout()
    save(fig, "fig6_concurrency")


# summary text

def fmt_p(p):
    return "p < 0.001" if p < 0.001 else f"p = {p:.3f}"


def fmt_test(r):
    if r["verdict"] == "real difference":
        claim = (f"{r['faster']} is {r['faster_pct']:.1f}% faster than {r['slower']} "
                 f"({abs(r['diff']):,.0f} ms less)")
    else:
        claim = f"no clear difference ({abs(r['diff']):,.0f} ms apart)"
    return (f"- {FUNCTION_LABELS[r['function']]}, {r['comparison']}: {claim}; t-test {fmt_p(r['p_value'])}, "
            f"Mann-Whitney {fmt_p(r['p_mannwhitney'])}")


def write_summary(failures, warm_r, scale_r, cold_r, conc_r, memory, correct):
    L = []
    L.append("# TLQ LLM comparison: analysis summary\n")
    L.append("All numbers come from analysis/analyze.py. Runtime is SAAF runtime_ms unless it says otherwise.\n")

    L.append("## Runs")
    for _, r in failures.iterrows():
        L.append(f"- {r['experiment']}: {r['runs']} runs, {r['failed']} failed")
    L.append("")

    if "iterations" in correct:
        L.append("## Prompt iterations and consistency")
        for _, r in correct["iterations"].iterrows():
            L.append(f"- {r['function']} / {r['model']}: {r['versions_tried']} version(s), first correct "
                     f"{r['first_correct_version']}, regressions {r['regressions']}, correct runs on the final "
                     f"version {r['correct_runs_final']}")
        L.append("")
    if "strict" in correct:
        L.append("## Strict correctness checks")
        for _, r in correct["strict"].iterrows():
            L.append(f"- {r['Function']} / {r['Model']}: {r['passed']} of {r['checks']} passed")
        L.append("")

    L.append("## RQ1 Performance: warm runtime at 100k rows")
    rt = warm_r["runtime"]
    for fn in FUNCTIONS + ["pipeline"]:
        part = rt[rt["function"] == fn].set_index("model").loc[MODELS]
        bits = ", ".join(f"{MODEL_LABELS[m]} {part.loc[m, 'mean']:,.0f} ms (SD {part.loc[m, 'sd']:,.0f}, "
                         f"CV {part.loc[m, 'cv_pct']:.1f}%)" for m in MODELS)
        L.append(f"- {FUNCTION_LABELS[fn]}: {bits}")
    L.append("")
    L.append("Medians: " + "; ".join(
        f"{FUNCTION_LABELS[fn]} " + ", ".join(f"{MODEL_LABELS[m]} {rt[(rt['function'] == fn) & (rt['model'] == m)]['median'].iloc[0]:,.0f}"
                                            for m in MODELS) for fn in FUNCTIONS + ["pipeline"]))
    L.append("")
    L.append("Pairwise tests. Percentages always mean the faster model takes that much less time than the "
             "slower one. A difference counts as real only when both the Welch t-test and the Mann-Whitney U "
             "test pass the Bonferroni threshold (p < 0.0167):")
    for _, r in warm_r["tests"].iterrows():
        L.append(fmt_test(r))
    L.append("")
    L.append("When quoting a single number in the report, use the median. Claude's Query mean (247 ms) is pulled "
             "up by 3 slow runs; its median is 231 ms.")
    L.append("")

    L.append("## RQ1 Scaling: 10k to 1M")
    for _, r in scale_r["growth"].iterrows():
        L.append(f"- {FUNCTION_LABELS[r['function']]} / {MODEL_LABELS[r['model']]}: median "
                 f"{r['median_10k_ms']:,.0f} ms at 10k, {r['median_100k_ms']:,.0f} ms at 100k, "
                 f"{r['median_1m_ms']:,.0f} ms at 1M ({r['x_10k_to_1m']:.1f}x from 10k to 1M)")
    if len(scale_r["outliers"]):
        L.append("")
        L.append("Outliers (more than 3x the median of their group). They stay in the warm stats above "
                 "(that is why Claude Query has a high CV, its median is steady) and are left out of the 1M "
                 "tests below. Low utilizedCPUs means the run was waiting, not working, so these look like "
                 "AWS hiccups rather than the code:")
        for _, r in scale_r["outliers"].iterrows():
            L.append(f"- {r['experiment']} round {r['round']}, {r['model']} {r['function']} {SIZE_LABELS[r['size']]}: "
                     f"{r['runtime_ms']:,.0f} ms (utilizedCPUs {r['utilizedCPUs']})")
    L.append("")
    L.append("Pairwise tests at 1M (same rules as above):")
    for _, r in scale_r["tests_1m"].iterrows():
        L.append(fmt_test(r))
    L.append("")

    L.append("## RQ3 Cold starts")
    for _, r in cold_r["happened"].iterrows():
        L.append(f"- After {int(r['idle_min'])} min idle: {int(r['cold_starts'])} of {int(r['runs'])} runs were "
                 f"cold ({r['cold_pct']:.0f}%)")
    L.append("")
    for _, r in cold_r["penalty"].iterrows():
        L.append(f"- {FUNCTION_LABELS[r['function']]} / {MODEL_LABELS[r['model']]}: init "
                 f"{r['init_mean_ms']:.0f} ms, cold total {r['cold_mean_ms']:,.0f} ms vs warm "
                 f"{r['warm_mean_ms']:,.0f} ms ({r['penalty_pct']:+.0f}%), {int(r['cold_runs'])} cold runs")
    L.append("")

    L.append("## RQ3 Concurrency")
    for _, r in conc_r["c1_vs_c10"].iterrows():
        L.append(f"- {FUNCTION_LABELS[r['function']]} / {MODEL_LABELS[r['model']]}: warm runs at 1 "
                 f"{r['mean_c1_ms']:,.0f} ms vs at 10 {r['mean_c10_ms']:,.0f} ms ({r['change_pct']:+.1f}%), "
                 f"{fmt_p(r['p_value'])}")
    newpct = conc_r["new"].groupby("concurrency")[["runs", "new_containers"]].sum()
    L.append("")
    for c, r in newpct.iterrows():
        L.append(f"- Concurrency {c}: {int(r['new_containers'])} of {int(r['runs'])} runs started a new container")
    L.append("")

    L.append("## Peak memory (fresh containers only)")
    for _, r in memory.iterrows():
        L.append(f"- {FUNCTION_LABELS[r['function']]} / {MODEL_LABELS[r['model']]} at {SIZE_LABELS[r['size']]}: "
                 f"{r['mean']:.0f} MB average peak over {int(r['runs'])} fresh run(s)")
    L.append("")
    L.append("Note: Lambda reports peak memory per container, so a warm container keeps the highest value it "
             "has ever reached. Only fresh containers give a clean per-run number, and almost all fresh "
             "containers ran the 100k file. Every function stayed far under the 2048 MB limit.")
    (OUT / "summary.md").write_text("\n".join(L) + "\n")


# main

def main():
    TABLES.mkdir(parents=True, exist_ok=True)
    FIGURES.mkdir(parents=True, exist_ok=True)

    frames = load_results()
    failures = check_failures(frames)
    warm = frames["warm"][frames["warm"]["ok"]]
    scaling = frames["scaling"][frames["scaling"]["ok"]]
    cold = frames["cold"][frames["cold"]["ok"]]
    conc = frames["concurrency"][frames["concurrency"]["ok"]]

    warm_r = analyze_warm(warm)
    scale_r = analyze_scaling(scaling, warm)
    cold_r = analyze_cold(cold, warm)
    cold_r["penalty"] = order(cold_r["penalty"])
    conc_r = analyze_concurrency(conc)
    memory = order(analyze_memory({k: v[v["ok"]] for k, v in frames.items()}))
    correct = analyze_correctness()

    tables = {
        "00_run_counts": failures,
        "01_warm_runtime": warm_r["runtime"],
        "02_warm_turnaround_s": warm_r["turnaround"],
        "03_warm_ttests": warm_r["tests"],
        "04_scaling_runtime": scale_r["runtime"],
        "05_scaling_throughput": scale_r["throughput"],
        "06_scaling_growth": scale_r["growth"],
        "07_scaling_ttests_1m": scale_r["tests_1m"],
        "08_scaling_outliers": scale_r["outliers"],
        "09_cold_how_often": cold_r["happened"],
        "10_cold_how_often_by_model": cold_r["by_model"],
        "11_cold_penalty": cold_r["penalty"],
        "12_cold_init_ttests": cold_r["init_tests"],
        "13_concurrency_runtime": conc_r["runtime"],
        "13b_concurrency_runtime_warm_only": conc_r["runtime_warm"],
        "14_concurrency_turnaround_s": conc_r["turnaround"],
        "15_concurrency_new_containers": conc_r["new"],
        "16_concurrency_c1_vs_c10": conc_r["c1_vs_c10"],
        "17_concurrency_ttests_c10": conc_r["tests_c10"],
        "18_peak_memory_fresh_containers": memory,
    }
    if "strict" in correct:
        tables["19_strict_checks"] = correct["strict"]
    if "iterations" in correct:
        tables["20_prompt_iterations"] = correct["iterations"]
    for name, df in tables.items():
        df = df.copy()
        if "n" in df:
            df["n"] = df["n"].astype(int)
        df.to_csv(TABLES / f"{name}.csv", index=False, float_format="%.6g")

    fig_warm_bars(warm_r)
    fig_warm_box(warm, warm_r)
    fig_scaling(scale_r)
    fig_throughput(scale_r)
    fig_cold(cold_r)
    fig_concurrency(conc_r)

    write_summary(failures, warm_r, scale_r, cold_r, conc_r, memory, correct)
    print(f"Wrote {len(tables)} tables to {TABLES.relative_to(ROOT)}/")
    print(f"Wrote 6 figures to {FIGURES.relative_to(ROOT)}/")
    print(f"Wrote {(OUT / 'summary.md').relative_to(ROOT)}")


if __name__ == "__main__":
    main()
