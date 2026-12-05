"""Run one prompt version on Lambda, download its output, check it, and log it.

Covers the three checks from the protocol for one model's function:
  Runs      no crash on the 10k file (the Lambda response has no error)
  Correct   the 10k output matches the reference (check.py)
  Finishes  the 1M file completes within the 15-minute Lambda limit
It stops at the first failed check, the same order the log uses.

Usage:
  python reference/run_check.py <function> <model> <version> [options]
  python reference/run_check.py setup

  function   transform, load or query
  model      claude, chatgpt or gemini
  version    the prompt version, e.g. v2

Options:
  --recorded "..."  override the log's model name. By default it's the model ID
                    the API reported (from chats/<model>/<F>_<version>.json,
                    saved by ask_model.py), else the ID in models.json.
  --run N           consistency rerun number: logs the version as "v2 run N"
                    with no code file
  --sizes 10k,1m    which files to run (default: 10k,1m)
  --log             add the result row to the function's log, log_T.csv,
                    log_L.csv or log_Q.csv (otherwise it's only printed)

  setup             uploads data/sales_*.csv to input/ and any reference files
                    (reference/transformed_sales_*.csv, reference/sales_*.db)
                    to reference/ in your bucket. Run it once, and again when
                    a reference file changes.

Before the first run:
  pip install -r requirements.txt
  aws login                             (sign in to your own AWS account)
  copy run_settings.example.json run_settings.json, and set your bucket

Get the model's code with reference/ask_model.py and upload it to its function
before running this; the script only invokes it. Everything a run produces is saved under runs/ (ignored by git).
"""
import csv
import json
import shutil
import sys
import time
from datetime import date
from pathlib import Path

try:
    import boto3
    from botocore.config import Config
    from botocore.exceptions import ClientError, ReadTimeoutError
except ImportError:
    sys.exit("boto3 isn't installed. Run: pip install -r requirements.txt")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check  # noqa: E402  (reference/check.py)

REPO = Path(__file__).resolve().parent.parent
SETTINGS_FILE = REPO / "run_settings.json"
LOG_HEADER = ["Date", "Function", "Version", "Model (as recorded)", "Result",
              "Failed check", "Error / first mismatch", "Code file"]
RUNS_DIR = REPO / "runs"
QUERY_REQUESTS = REPO / "reference" / "query_requests.json"
QUERY_REFERENCE_DIR = REPO / "reference" / "query"

FUNCTIONS = {"transform": "T", "load": "L", "query": "Q"}
MODELS = ("claude", "chatgpt", "gemini")
MODELS_FILE = REPO / "models.json"


def recorded_name(model, letter, version):
    """The log's "Model (as recorded)": the model ID the API reported for this
    version (saved by ask_model.py), else the ID in models.json."""
    chat = REPO / "chats" / model / f"{letter}_{version}.json"
    if chat.exists():
        reported = json.loads(chat.read_text(encoding="utf-8")).get("reported_model")
        if reported:
            return f"{reported} (API, default settings)"
    model_id = json.loads(MODELS_FILE.read_text(encoding="utf-8"))[model]["model"]
    return f"{model_id} (API, default settings)"

# Lambda's limit is 900 s; wait a little longer so Lambda reports the timeout
# itself instead of the client giving up first.
LAMBDA_CLIENT_CONFIG = Config(read_timeout=960, connect_timeout=10, retries={"max_attempts": 0})


# --- Event payloads -----------------------------------------------------------
# DRAFT: these follow "Event payloads and responses" in the protocol. Update this
# section if the team changes the payloads, keys or S3 layout.
#
# Each function returns a list of runs: (label, event, output) where output is
# ("s3", key, suffix) for an output file in S3, or ("inline", None, ".json")
# for results that come back in the response.

def transform_runs(bucket, model, size):
    key = f"{model}/transformed/sales_{size}.csv"
    event = {"bucket": bucket, "input_key": f"input/sales_{size}.csv", "output_key": key}
    return [("transform", event, ("s3", key, ".csv"))]


def load_runs(bucket, model, size):
    key = f"{model}/db/sales_{size}.db"
    event = {"bucket": bucket, "input_key": f"reference/transformed_sales_{size}.csv", "db_key": key}
    return [("load", event, ("s3", key, ".db"))]


def query_runs(bucket, model, size):
    # query_requests.json is a list of
    #   {"name": "by_region", "request": {"group_by": [...], "filters": {...}}, "ordered": false}
    # with one select-all request: {"name": "all_rows", "request": {"select_all": true}}.
    # Reference output for each: reference/query/<name>_10k.json
    if not QUERY_REQUESTS.exists():
        sys.exit(f"Missing {QUERY_REQUESTS.relative_to(REPO)}: the Query owner writes it")
    runs = []
    for req in json.loads(QUERY_REQUESTS.read_text(encoding="utf-8")):
        event = {"bucket": bucket, "db_key": f"reference/sales_{size}.db", **req["request"]}
        if req["request"].get("select_all"):
            key = f"{model}/query/{req['name']}_{size}.json"
            event["output_key"] = key
            output = ("s3", key, ".json")
        else:
            output = ("inline", None, ".json")
        runs.append((req["name"], event, output, req.get("ordered", False)))
    return runs


def reference_for(function, label, size):
    if function in ("transform", "load"):
        return REPO / "reference" / f"transformed_sales_{size}.csv"
    return QUERY_REFERENCE_DIR / f"{label}_{size}.json"


# --- Running ------------------------------------------------------------------

class Failed(Exception):
    def __init__(self, failed_check, detail):
        super().__init__(detail)
        self.failed_check = failed_check
        self.detail = detail


def load_settings():
    if not SETTINGS_FILE.exists():
        sys.exit("Missing run_settings.json: copy run_settings.example.json and set your bucket")
    settings = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    if not settings.get("bucket") or "<" in settings["bucket"]:
        sys.exit("Set your bucket name in run_settings.json")
    return settings


def aws_session(settings):
    return boto3.Session(profile_name=settings.get("profile") or None,
                         region_name=settings.get("region") or "us-east-2")


def invoke(lambda_client, function_name, event, size):
    """Invoke synchronously. Returns (SAAF response, client seconds) or raises Failed."""
    started = time.perf_counter()
    try:
        response = lambda_client.invoke(FunctionName=function_name,
                                        InvocationType="RequestResponse",
                                        Payload=json.dumps(event).encode("utf-8"))
    except ReadTimeoutError:
        raise Failed("Finishes", f"no response after {LAMBDA_CLIENT_CONFIG.read_timeout} s on {size}")
    except ClientError as e:
        # AWS-side problems (wrong function name, permissions) are setup issues,
        # not model failures: stop without a result.
        sys.exit(f"AWS error invoking {function_name}: {e}\nThis is a setup problem, not a model failure.")
    seconds = time.perf_counter() - started

    body = json.loads(response["Payload"].read() or b"null")
    if response.get("FunctionError"):
        # The function failed outside the wrapper's try/except: a timeout, an
        # import error in the model's file, an unserializable return value...
        error_type = (body or {}).get("errorType", "")
        message = (body or {}).get("errorMessage", str(body))
        if "Timedout" in error_type or "timed out" in message.lower():
            raise Failed("Finishes", f"timed out on {size}: {message}")
        raise Failed("Runs", f"{error_type}: {message}" if error_type else message)
    if not isinstance(body, dict):
        raise Failed("Runs", f"unexpected response: {body!r}")
    if "error" in body:  # the model's handler raised; the wrapper caught it
        raise Failed("Runs", body["error"])
    return body, seconds


def run_and_check(function, model, version_label, sizes, settings, save_dir):
    session = aws_session(settings)
    lambda_client = session.client("lambda", config=LAMBDA_CLIENT_CONFIG)
    s3 = session.client("s3")
    bucket = settings["bucket"]
    function_name = f"tlq-{function}-{model}"
    builders = {"transform": transform_runs, "load": load_runs, "query": query_runs}

    for size in sizes:
        for run in builders[function](bucket, model, size):
            label, event, (where, key, suffix) = run[0], run[1], run[2]
            ordered = run[3] if len(run) > 3 else False
            tag = f"{label}_{size}"
            if where == "s3":
                # Remove any output an earlier run left at this key, so a model
                # that writes nothing can't pass on a previous version's file.
                s3.delete_object(Bucket=bucket, Key=key)
            print(f"  {function_name} {tag}: invoking...", flush=True)

            body, seconds = invoke(lambda_client, function_name, event, size)
            (save_dir / f"{tag}_response.json").write_text(json.dumps(body, indent=2), encoding="utf-8")
            print(f"    ok in {seconds:.1f} s (SAAF runtime {body.get('runtime')} ms, "
                  f"user runtime {body.get('userRuntime')} ms), returned {short(body.get('result'))}")

            if size != "10k":
                continue  # correctness is judged on the 10k file only

            output_path = save_dir / f"{tag}_output{suffix}"
            if where == "s3":
                try:
                    s3.download_file(bucket, key, str(output_path))
                except ClientError as e:
                    raise Failed("Correct", f"no output at s3://{bucket}/{key} ({error_code(e)})")
            else:
                output_path.write_text(json.dumps(body.get("result"), indent=2), encoding="utf-8")

            reference = reference_for(function, label, size)
            if not reference.exists():
                sys.exit(f"Missing reference {reference.relative_to(REPO)}")
            try:
                if function == "transform":
                    check.check_transform(str(output_path), str(reference))
                elif function == "load":
                    check.check_load(str(output_path), str(reference))
                else:
                    check.check_query(str(output_path), str(reference), ordered)
            except check.Mismatch as m:
                raise Failed("Correct", f"{tag}: {m}" if function == "query" else str(m))
            print(f"    check.py: PASS")


def short(value, limit=120):
    text = json.dumps(value) if not isinstance(value, str) else value
    return text if len(text) <= limit else text[:limit] + "..."


def error_code(e):
    return e.response.get("Error", {}).get("Code", "error")


def log_row(function, model, version_label, code_file, recorded, failure):
    return [
        date.today().isoformat(),
        FUNCTIONS[function],
        version_label,
        recorded,
        "Fail" if failure else "Pass",
        failure.failed_check if failure else "",
        " ".join(failure.detail.split()) if failure else "",  # one line for the CSV
        code_file,
    ]


# --- Setup --------------------------------------------------------------------

def setup():
    settings = load_settings()
    s3 = aws_session(settings).client("s3")
    bucket = settings["bucket"]
    uploads = [(p, f"input/{p.name}") for p in sorted((REPO / "data").glob("sales_*.csv"))]
    uploads += [(p, f"reference/{p.name}") for p in sorted((REPO / "reference").glob("transformed_sales_*.csv"))]
    uploads += [(p, f"reference/{p.name}") for p in sorted((REPO / "reference").glob("sales_*.db"))]
    for size in ("10k", "100k", "1m"):
        if not (REPO / "data" / f"sales_{size}.csv").exists():
            print(f"  skipping data/sales_{size}.csv: not found")
    if not (REPO / "reference" / "transformed_sales_1m.csv").exists():
        print("  note: no reference/transformed_sales_1m.csv. Load's 1M run needs it: make it with\n"
              "        python reference/make_transform_reference.py data/sales_1m.csv reference/transformed_sales_1m.csv")
    for path, key in uploads:
        print(f"  uploading {path.relative_to(REPO)} -> s3://{bucket}/{key}", flush=True)
        s3.upload_file(str(path), bucket, key)
    print("done")


# --- Main ---------------------------------------------------------------------

def parse_args(argv):
    args = {"run": None, "recorded": None, "sizes": ["10k", "1m"], "log": False}
    positional = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--log":
            args["log"] = True
        elif a in ("--run", "--recorded", "--sizes") and i + 1 < len(argv):
            value = argv[i + 1]
            i += 1
            if a == "--run":
                args["run"] = int(value)
            elif a == "--recorded":
                args["recorded"] = value
            else:
                args["sizes"] = [s.strip() for s in value.split(",") if s.strip()]
        elif a.startswith("--"):
            sys.exit(f"Unknown option {a}\n\n{__doc__}")
        else:
            positional.append(a)
        i += 1
    if len(positional) != 3 or positional[0] not in FUNCTIONS or positional[1] not in MODELS:
        sys.exit(__doc__)
    args["function"], args["model"], args["version"] = positional
    if not args["version"].startswith("v"):
        sys.exit("Version should look like v1, v2, ...")
    for s in args["sizes"]:
        if s not in ("10k", "100k", "1m"):
            sys.exit(f"Unknown size {s}: use 10k, 100k or 1m")
    return args


def main(argv):
    if argv[:1] == ["setup"]:
        setup()
        return 0

    args = parse_args(argv)
    function, model, version = args["function"], args["model"], args["version"]
    letter = FUNCTIONS[function]
    recorded = args["recorded"] or recorded_name(model, letter, version)

    if args["run"]:
        version_label = f"{version} run {args['run']}"
        code_file = ""
    else:
        version_label = version
        code_file = f"code/{model}/{letter}_{version}.py"
        if not (REPO / code_file).exists():
            print(f"  warning: {code_file} isn't in the repo yet. Run reference/ask_model.py first.")

    settings = load_settings()
    save_dir = RUNS_DIR / model / f"{letter}_{version_label.replace(' ', '_')}"
    if save_dir.exists():  # a rerun replaces the earlier attempt's files
        shutil.rmtree(save_dir)
    save_dir.mkdir(parents=True)

    print(f"{letter} {version_label} on {model}, sizes {', '.join(args['sizes'])}")
    failure = None
    try:
        run_and_check(function, model, version_label, args["sizes"], settings, save_dir)
    except Failed as f:
        failure = f
        print(f"    FAIL ({f.failed_check}): {f.detail}")

    row = log_row(function, model, version_label, code_file, recorded, failure)
    print()
    print("PASS" if not failure else f"FAIL: {failure.failed_check}")
    print("log row: " + ",".join(csv_cell(c) for c in row))
    if args["log"]:
        print(f"added to {append_log(letter, row).name}")
    print(f"responses and outputs saved in {save_dir.relative_to(REPO)}")
    return 1 if failure else 0


def append_log(letter, row):
    """Add a row to that function's log (log_T.csv, log_L.csv or log_Q.csv).
    One file per function, so owners don't get merge conflicts."""
    path = REPO / f"log_{letter}.csv"
    new = not path.exists()
    with open(path, "a+b") as f:  # make sure the last row ends with a newline
        if not new and f.tell() > 0:
            f.seek(-1, 2)
            if f.read(1) != b"\n":
                f.write(b"\n")
    with open(path, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        if new:
            writer.writerow(LOG_HEADER)
        writer.writerow(row)
    return path


def csv_cell(value):
    text = str(value)
    return '"' + text.replace('"', '""') + '"' if any(c in text for c in ',"\n') else text


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
