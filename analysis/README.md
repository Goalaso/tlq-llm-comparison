# Phase 2 analysis

`analyze.py` reads Jacob's experiment results and makes the tables and graphs for the report.

## Run it

From the repo root, in WSL with the venv active:

```bash
pip install pandas scipy matplotlib
python analysis/analyze.py
```

## What it reads

- `results/warm.csv`, `results/scaling.csv`, `results/cold.csv`, `results/concurrency.csv`
- `strict_results.csv`
- every `log_*.csv` (prompt iterations and consistency runs)

## What it writes

- `analysis/summary.md`: the key numbers in plain text, grouped by research question
- `analysis/tables/*.csv`: one table per analysis (means, SD, CV, medians, t-tests, cold starts, concurrency, memory)
- `analysis/figures/*.png`: six graphs for the report

| Figure | Shows |
|---|---|
| fig1_warm_runtime | median warm runtime per model at 100k (T, L, Q and full pipeline) |
| fig2_warm_distribution | box plots of the same 100 runs, shows spread and outliers |
| fig3_scaling | median runtime at 10k, 100k, 1M (log scale) |
| fig4_throughput | records per second at each size |
| fig5_cold_vs_warm | warm runtime vs cold runtime plus init time |
| fig6_concurrency | warm runtime at 1, 5 and 10 runs at the same time |

## Methods in one paragraph

Runtime is SAAF `runtime_ms`. For each model and function we report the mean, standard deviation,
CV (SD / mean), median, quartiles, min, 95th percentile and max. Figure 1 shows medians with the
middle 50% of runs as error bars, because a few slow runs can pull a mean up. Models are compared in
pairs with Welch's t-test and a Mann-Whitney U test; with three pairs per function the threshold is
p < 0.0167 (Bonferroni). A difference only counts as real when both tests agree. Percentages are always
written as "the faster model takes X% less time than the slower one". The 100k numbers in the
scaling analysis come from the warm runs. A run counts as an outlier when it took more than 3x its
group's median; outliers stay in the warm stats but are left out of the 1M tests. Cold starts are
counted from SAAF's `newcontainer` flag, not from the idle time. Figure 6 only uses warm calls, so
cold start time doesn't get mixed into the concurrency comparison. Peak memory only uses runs in a
fresh container, because Lambda reports the peak for the whole container.
