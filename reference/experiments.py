"""Phase 2 performance experiments on the 9 final functions.

Runs each experiment on all three models' pipelines from this machine,
rotating the model order every round so all three share the same time window.
Every invocation becomes one row in results/<experiment>.csv, written as soon
as its round finishes, so an interrupted run loses at most one round: run the
same command again and it skips the rounds already saved.

Experiments:
  warm         WARM_ROUNDS rounds of one 100k-row pipeline per model, on warm
               containers
  scaling      SCALING_ROUNDS rounds of the 10k and 1M pipelines per model
  concurrency  CONCURRENCY_ROUNDS rounds of 1, 5 and 10 pipelines started at
               the same moment, per model
  cold         COLD_ROUNDS rounds per idle length (5 and 10 minutes): wait,
               then call all 9 functions at once on the 100k reference inputs.
               Each function has then been idle for exactly that long.

A pipeline is Transform on input/sales_<size>.csv, then Load on that model's
own Transform output, then Query on that model's own database with
QUERY_REQUEST. If a step fails, the rest of that pipeline is skipped and the
failure is recorded.

Usage:
  python reference/experiments.py <experiment>... [--rounds N] [--dry-run]
  python reference/experiments.py all

  --rounds N   override the number of rounds (for a quick trial)
  --dry-run    print the plan and a time estimate without invoking anything

Needs the same setup as run_check.py (run_settings.json and `aws login`;
sessions last up to 12 hours, so sign in right before a long run). If the
credentials expire mid-run, the script stops; sign in and run it again.
"""
import csv
import base64
import json
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_check import MODELS, REPO, aws_session, load_settings  # noqa: E402

try:
    from botocore.config import Config
    from botocore.exceptions import BotoCoreError, ClientError
except ImportError:
    sys.exit("boto3 isn't installed. Run: pip install -r requirements.txt")

# --- Settings -------------------------------------------------------------------

WARM_ROUNDS = 100
SCALING_ROUNDS = 10
SCALING_SIZES = ("10k", "1m")
CONCURRENCY_ROUNDS = 5
CONCURRENCY_LEVELS = (1, 5, 10)
COLD_ROUNDS = 5
COLD_IDLE_MINUTES = (5, 10)
QUERY_REQUEST = {"group_by": ["region"]}
RESULTS_DIR = REPO / "results"

FUNCTIONS = ("transform", "load", "query")
EXPERIMENTS = ("warm", "scaling", "concurrency", "cold")
AUTH_ERRORS = {"ExpiredToken", "ExpiredTokenException", "UnrecognizedClientException",
               "InvalidSignatureException", "AccessDeniedException"}

COLUMNS = [
    "experiment", "round", "unit", "model", "function", "size", "concurrency", "slot",
    "idle_target_s", "idle_actual_s", "started_utc", "client_s", "ok", "error", "rows",
    "runtime_ms", "userRuntime_ms", "frameworkRuntime_ms", "init_ms", "duration_ms", "billed_ms", "max_memory_mb",
    "newcontainer", "containerID",
    "cpuType", "cpuUserDelta", "cpuKernelDelta", "cpuIdleDelta", "cpuIOWaitDelta", "cpuStealDelta",
    "utilizedCPUs", "availableCPUs", "pageFaultsDelta", "majorPageFaultsDelta", "freeMemory",
    "functionMemory",
]
SAAF_FIELDS = {"runtime_ms": "runtime", "userRuntime_ms": "userRuntime", "frameworkRuntime_ms": "frameworkRuntime"}
# From the REPORT line of Lambda's log tail. Init Duration appears only on a cold start.
REPORT_FIELDS = {"init_ms": r"Init Duration: ([\d.]+) ms", "duration_ms": r"\tDuration: ([\d.]+) ms",
                 "billed_ms": r"Billed Duration: ([\d.]+) ms", "max_memory_mb": r"Max Memory Used: (\d+) MB"}


class Stop(Exception):
    """Credentials or setup problem: stop the whole run (the round isn't saved)."""


# --- Invoking ---------------------------------------------------------------------

class Runner:
    def __init__(self, settings):
        self.bucket = settings["bucket"]
        self.client = aws_session(settings).client("lambda", config=Config(
            read_timeout=960, connect_timeout=10, retries={"max_attempts": 0}, max_pool_connections=64))
        self.last_end = {}  # function name -> perf_counter when its last call returned
        self.lock = threading.Lock()

    def invoke(self, model, function, event, row):
        """Call tlq-<function>-<model> once and fill in row. Returns the model's result or None."""
        name = f"tlq-{function}-{model}"
        started = time.perf_counter()
        with self.lock:
            last = self.last_end.get(name)
        row.update(model=model, function=function,
                   idle_actual_s=round(started - last, 1) if last else "",
                   started_utc=datetime.now(timezone.utc).isoformat(timespec="milliseconds"))
        try:
            response = self.client.invoke(FunctionName=name, InvocationType="RequestResponse", LogType="Tail",
                                          Payload=json.dumps(event).encode("utf-8"))
            body = json.loads(response["Payload"].read() or b"null")
            row.update(report_fields(response.get("LogResult")))
            error = None
            if response.get("FunctionError"):
                body = body or {}
                error = f"{body.get('errorType', 'FunctionError')}: {body.get('errorMessage', '')}"
            elif not isinstance(body, dict):
                error, body = f"unexpected response {body!r}", {}
            elif "error" in body:
                error = body["error"]
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "")
            if code in AUTH_ERRORS or code == "ResourceNotFoundException":
                raise Stop(f"{name}: {code}: {e}") from e
            body, error = {}, f"{code}: {e}"
        except BotoCoreError as e:  # read timeout, connection reset
            if "credential" in str(e).lower() or "token" in str(e).lower():
                raise Stop(f"{name}: {e}") from e
            body, error = {}, f"{type(e).__name__}: {e}"
        ended = time.perf_counter()
        with self.lock:
            self.last_end[name] = ended

        result = body.get("result") if not error else None
        row.update(client_s=round(ended - started, 4), ok=error is None, error=(error or "")[:300],
                   rows=rows_of(result))
        for column, key in SAAF_FIELDS.items():
            row[column] = body.get(key, "")
        for column in COLUMNS[COLUMNS.index("newcontainer"):]:
            if column not in row or row[column] in ("", None):
                row[column] = body.get(column, "")
        return result

    def pipeline(self, model, size, prefix, base, rows):
        """Transform, Load, Query for one model; appends one row per step to rows."""
        keys = {"csv": f"{model}/exp/{prefix}/transformed_{size}.csv", "db": f"{model}/exp/{prefix}/sales_{size}.db"}
        events = {
            "transform": {"bucket": self.bucket, "input_key": f"input/sales_{size}.csv", "output_key": keys["csv"]},
            "load": {"bucket": self.bucket, "input_key": keys["csv"], "db_key": keys["db"]},
            "query": {"bucket": self.bucket, "db_key": keys["db"], **QUERY_REQUEST},
        }
        for function in FUNCTIONS:
            row = dict(base, size=size)
            self.invoke(model, function, events[function], row)
            rows.append(row)
            if not row["ok"]:
                break

    def prime(self, size="100k"):
        """One unrecorded pipeline per model, so containers are warm and last-call times known."""
        print("  warming up all 9 functions (not recorded)...", flush=True)
        rows = {m: [] for m in MODELS}
        with ThreadPoolExecutor(len(MODELS)) as pool:
            list(pool.map(lambda m: self.pipeline(m, size, "prime", {}, rows[m]), MODELS))
        for model, model_rows in rows.items():
            for r in model_rows:
                if not r["ok"]:
                    print(f"  warning: warm-up {r['function']} on {model} failed: {r['error']}", flush=True)


def report_fields(log_result):
    """Lambda's own timings from the REPORT line; init_ms is 0 when there was no cold start."""
    text = base64.b64decode(log_result).decode("utf-8", "replace") if log_result else ""
    if "REPORT RequestId" not in text:
        return {}
    found = {column: (m.group(1) if (m := re.search(pattern, text)) else "") for column, pattern in REPORT_FIELDS.items()}
    found["init_ms"] = found["init_ms"] or 0
    return found


def rows_of(result):
    if not isinstance(result, dict):
        return ""
    for key in ("rows_out", "rows_loaded", "rows_returned"):
        if key in result:
            return result[key]
    if isinstance(result.get("results"), list):
        return len(result["results"])
    return ""


def rotated(round_number):
    k = round_number % len(MODELS)
    return MODELS[k:] + MODELS[:k]


# --- Experiments ------------------------------------------------------------------
# Each experiment is a list of units (one round of it). unit_id is unique within
# the experiment, so a restart skips units already in the results file.

def units(experiment, rounds):
    if experiment == "warm":
        return [(f"r{r}", {"round": r}) for r in range(rounds)]
    if experiment == "scaling":
        return [(f"r{r}-{size}", {"round": r, "size": size}) for r in range(rounds) for size in SCALING_SIZES]
    if experiment == "concurrency":
        return [(f"r{r}-c{n}", {"round": r, "concurrency": n}) for r in range(rounds) for n in CONCURRENCY_LEVELS]
    return [(f"r{r}-idle{m}", {"round": r, "idle_target_s": m * 60}) for r in range(rounds) for m in COLD_IDLE_MINUTES]


def run_unit(runner, experiment, unit_id, spec):
    base = {"experiment": experiment, "round": spec["round"], "unit": unit_id, "concurrency": 1, "slot": 0,
            "idle_target_s": ""}
    rows = []
    if experiment == "warm":
        for model in rotated(spec["round"]):
            runner.pipeline(model, "100k", "warm", base, rows)
    elif experiment == "scaling":
        for model in rotated(spec["round"]):
            runner.pipeline(model, spec["size"], "scaling", base, rows)
    elif experiment == "concurrency":
        n = spec["concurrency"]
        for model in rotated(spec["round"]):
            barrier = threading.Barrier(n)
            slot_rows = [[] for _ in range(n)]

            def one(slot):
                barrier.wait()  # start all n pipelines at the same moment
                runner.pipeline(model, "100k", f"c{slot}", dict(base, concurrency=n, slot=slot), slot_rows[slot])

            with ThreadPoolExecutor(n) as pool:
                for f in [pool.submit(one, s) for s in range(n)]:
                    f.result()
            for r in slot_rows:
                rows.extend(r)
    else:  # cold
        idle = spec["idle_target_s"]
        wait_until = time.perf_counter() + idle
        print(f"    idle {idle // 60} min (until {time.strftime('%H:%M', time.localtime(time.time() + idle))})...",
              flush=True)
        while (left := wait_until - time.perf_counter()) > 0:
            time.sleep(min(left, 60))
        base["idle_target_s"] = idle
        events = []
        for model in rotated(spec["round"]):
            b = runner.bucket
            events += [
                (model, "transform", {"bucket": b, "input_key": "input/sales_100k.csv",
                                      "output_key": f"{model}/exp/cold/transformed_100k.csv"}),
                (model, "load", {"bucket": b, "input_key": "reference/transformed_sales_100k.csv",
                                 "db_key": f"{model}/exp/cold/sales_100k.db"}),
                (model, "query", {"bucket": b, "db_key": "reference/sales_100k.db", **QUERY_REQUEST}),
            ]
        barrier = threading.Barrier(len(events))
        cold_rows = [dict(base, size="100k") for _ in events]

        def call(i):
            barrier.wait()
            runner.invoke(events[i][0], events[i][1], events[i][2], cold_rows[i])

        with ThreadPoolExecutor(len(events)) as pool:
            for f in [pool.submit(call, i) for i in range(len(events))]:
                f.result()
        rows = cold_rows
    return rows


def estimate(experiment, n_units):
    per_unit = {"warm": 3 * 4, "scaling": 3 * 25, "concurrency": 3 * 8, "cold": 0}[experiment]
    if experiment == "cold":
        return sum(m * 60 for m in COLD_IDLE_MINUTES) * n_units / len(COLD_IDLE_MINUTES) + n_units * 5
    return per_unit * n_units


def run_experiment(runner, experiment, rounds, dry_run):
    path = RESULTS_DIR / f"{experiment}.csv"
    done = set()
    if path.exists():
        with open(path, newline="", encoding="utf-8") as f:
            done = {r["unit"] for r in csv.DictReader(f)}
    todo = [(u, s) for u, s in units(experiment, rounds) if u not in done]
    seconds = estimate(experiment, len(todo))
    print(f"{experiment}: {len(todo)} runs to do ({len(done)} already saved in {path.relative_to(REPO)}), "
          f"about {seconds / 60:.0f} min")
    if dry_run or not todo:
        return
    runner.prime()
    new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore", lineterminator="\n")
        if new:
            writer.writeheader()
        for i, (unit_id, spec) in enumerate(todo, start=1):
            started = time.perf_counter()
            rows = run_unit(runner, experiment, unit_id, spec)
            writer.writerows(rows)
            f.flush()
            failed = sum(not r["ok"] for r in rows)
            print(f"  {experiment} {unit_id}: {len(rows)} calls in {time.perf_counter() - started:.0f} s"
                  f"{f', {failed} FAILED' if failed else ''}  ({i}/{len(todo)})", flush=True)


def main(argv):
    dry_run = "--dry-run" in argv
    rounds_override = None
    args = [a for a in argv if a != "--dry-run"]
    if "--rounds" in args:
        i = args.index("--rounds")
        rounds_override = int(args[i + 1])
        del args[i:i + 2]
    chosen = list(EXPERIMENTS) if args == ["all"] else args
    if not chosen or any(e not in EXPERIMENTS for e in chosen):
        sys.exit(__doc__)
    default_rounds = {"warm": WARM_ROUNDS, "scaling": SCALING_ROUNDS, "concurrency": CONCURRENCY_ROUNDS,
                      "cold": COLD_ROUNDS}
    RESULTS_DIR.mkdir(exist_ok=True)
    runner = None if dry_run else Runner(load_settings())
    started = time.perf_counter()
    try:
        for experiment in chosen:
            run_experiment(runner, experiment, rounds_override or default_rounds[experiment], dry_run)
    except Stop as s:
        print(f"\nSTOPPED: {s}\nThe round in progress wasn't saved. Fix this (usually `aws login`) and run the "
              f"same command again; it picks up where it stopped.")
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted. The round in progress wasn't saved; run the same command again to continue.")
        return 1
    if not dry_run:
        print(f"\ndone in {(time.perf_counter() - started) / 60:.0f} min")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
