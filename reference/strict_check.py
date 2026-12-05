"""Stricter checks of the final Load and Query functions, reported apart from the log.

The protocol's own checks (run_check.py) decide Pass or Fail and stay as they
are. This script adds checks the protocol's criteria leave out, for the
report's "stricter check" results:

  load    Every value of every row in the model's database matches the
          reference database (reference/sales_10k.db), not just the row
          count, revenue total and Order IDs. Also the table's column names,
          declared types, primary key and the type each value is stored as,
          and the returned rows_loaded.
  query   The extra requests in reference/query_strict_requests.json:
          grouping by two columns, a filter with a grouping, a filter on a
          number, and three requests that must be rejected with an error
          (an unknown group_by column, an unknown filter column, and a column
          name carrying SQL). Expected results are computed here in plain
          Python from the reference database's rows.

Usage:
  python reference/strict_check.py <function> <model> <version> [--log]

  function   load or query
  model      claude, chatgpt, gemini, or all
  version    the version deployed in tlq-<function>-<model>, e.g. v1 (only
             recorded, so the results say which code was checked)
  --log      add the results to strict_results.csv

Needs the same setup as run_check.py (run_settings.json, aws login, and the
reference files uploaded with run_check.py setup), plus reference/sales_10k.db
locally. Everything it downloads goes in runs/<model>/strict/.
"""
import csv
import json
import math
import sqlite3
import sys
import time
from collections import defaultdict
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check  # noqa: E402
from run_check import (LAMBDA_CLIENT_CONFIG, MODELS, REPO, RUNS_DIR, aws_session,  # noqa: E402
                       load_settings, short)

REFERENCE_DB = REPO / "reference" / "sales_10k.db"
STRICT_REQUESTS = REPO / "reference" / "query_strict_requests.json"
RESULTS_FILE = REPO / "strict_results.csv"
RESULTS_HEADER = ["Date", "Function", "Version", "Model", "Check", "Result", "Detail"]

# The protocol's schema: (column, declared type, SQLite storage class of its values)
SCHEMA = [
    ("region", "TEXT", "text"), ("country", "TEXT", "text"), ("item_type", "TEXT", "text"),
    ("sales_channel", "TEXT", "text"), ("order_priority", "TEXT", "text"), ("order_date", "TEXT", "text"),
    ("order_id", "INTEGER", "integer"), ("ship_date", "TEXT", "text"), ("units_sold", "INTEGER", "integer"),
    ("unit_price", "REAL", "real"), ("unit_cost", "REAL", "real"), ("total_revenue", "REAL", "real"),
    ("total_cost", "REAL", "real"), ("total_profit", "REAL", "real"),
    ("order_processing_time", "INTEGER", "integer"), ("gross_margin", "REAL", "real"),
]
COLUMNS = [name for name, _, _ in SCHEMA]


class Problem(Exception):
    pass


# --- Invoking -----------------------------------------------------------------

def invoke_raw(lambda_client, function_name, event):
    """Invoke and say how it ended: ("ok", result), ("raised", message) when the
    model's handler raised (the SAAF wrapper caught it), or ("crashed", message)
    when the function failed outside the wrapper."""
    response = lambda_client.invoke(FunctionName=function_name, InvocationType="RequestResponse",
                                    Payload=json.dumps(event).encode("utf-8"))
    body = json.loads(response["Payload"].read() or b"null")
    if response.get("FunctionError"):
        body = body or {}
        return "crashed", f"{body.get('errorType', '')}: {body.get('errorMessage', body)}".strip(": ")
    if isinstance(body, dict) and "error" in body:
        return "raised", str(body["error"])
    return "ok", (body or {}).get("result")


# --- Load -----------------------------------------------------------------------

def compare_databases(db_path, reference_path):
    """Raise Problem at the first difference from the reference database."""
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    ref = sqlite3.connect(f"file:{reference_path}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        if "sales" not in tables:
            raise Problem(f"no table named 'sales'; tables: {tables}")
        info = con.execute('PRAGMA table_info("sales")').fetchall()  # (cid, name, type, notnull, default, pk)
        names = [c[1] for c in info]
        if names != COLUMNS:
            raise Problem(f"columns are {names}, expected {COLUMNS}")
        for (_, name, declared, _, _, pk), (_, want, _) in zip(info, SCHEMA):
            if declared.upper() != want:
                raise Problem(f"column {name!r} is declared {declared!r}, expected {want}")
            if bool(pk) != (name == "order_id"):
                raise Problem(f"primary key is {[c[1] for c in info if c[5]]}, expected ['order_id']")
        for name, _, storage in SCHEMA:
            kinds = [r[0] for r in con.execute(f'SELECT DISTINCT typeof("{name}") FROM sales')]
            if kinds != [storage]:
                raise Problem(f"column {name!r} holds values stored as {kinds}, expected only {storage}")

        select = f'SELECT {", ".join(COLUMNS)} FROM sales ORDER BY order_id'
        got_rows = con.execute(select).fetchall()
        ref_rows = ref.execute(select).fetchall()
        if len(got_rows) != len(ref_rows):
            raise Problem(f"{len(got_rows)} rows, expected {len(ref_rows)}")
        for got, want in zip(got_rows, ref_rows):
            if got[6] != want[6]:
                raise Problem(f"order_id {want[6]} is missing (found {got[6]} in its place)")
            for name, g, w in zip(COLUMNS, got, want):
                same = (math.isclose(g, w, rel_tol=1e-12, abs_tol=1e-12)
                        if isinstance(w, float) and isinstance(g, (int, float)) else g == w)
                if not same:
                    raise Problem(f"order_id {want[6]}, column {name!r}: got {g!r}, expected {w!r}")
        return len(got_rows)
    finally:
        con.close()
        ref.close()


def strict_load(model, session, settings, save_dir):
    lambda_client = session.client("lambda", config=LAMBDA_CLIENT_CONFIG)
    s3 = session.client("s3")
    bucket = settings["bucket"]
    key = f"{model}/db/sales_10k.db"
    event = {"bucket": bucket, "input_key": "reference/transformed_sales_10k.csv", "db_key": key}
    s3.delete_object(Bucket=bucket, Key=key)
    outcome, result = invoke_raw(lambda_client, f"tlq-load-{model}", event)
    if outcome != "ok":
        return [("full table", "Fail", f"the function {outcome}: {result}")]

    results = []
    rows_loaded = result.get("rows_loaded") if isinstance(result, dict) else None
    results.append(("rows_loaded", "Pass" if rows_loaded == 9000 else "Fail",
                    f"returned {short(result)}" if rows_loaded != 9000 else "9000"))
    db_path = save_dir / "load_10k.db"
    s3.download_file(bucket, key, str(db_path))
    try:
        n = compare_databases(db_path, REFERENCE_DB)
        results.append(("full table", "Pass", f"all {n} rows, every column, schema and storage types match"))
    except Problem as p:
        results.append(("full table", "Fail", str(p)))
    return results


# --- Query ----------------------------------------------------------------------

def expected_query(request, rows):
    """The protocol's nine aggregations, computed in Python from the reference rows."""
    group_by = request.get("group_by", [])
    selected = [r for r in rows if all(r[k] == v for k, v in request.get("filters", {}).items())]
    groups = defaultdict(list)
    for r in selected:
        groups[tuple(r[c] for c in group_by)].append(r)
    out = []
    for key, rs in groups.items():
        n = len(rs)
        out.append({
            **dict(zip(group_by, key)),
            "avg_order_processing_time": math.fsum(r["order_processing_time"] for r in rs) / n,
            "avg_gross_margin_pct": math.fsum(r["gross_margin"] for r in rs) / n * 100,
            "avg_units_sold": math.fsum(r["units_sold"] for r in rs) / n,
            "max_units_sold": max(r["units_sold"] for r in rs),
            "min_units_sold": min(r["units_sold"] for r in rs),
            "total_units_sold": sum(r["units_sold"] for r in rs),
            "total_revenue": math.fsum(r["total_revenue"] for r in rs),
            "total_profit": math.fsum(r["total_profit"] for r in rs),
            "number_of_orders": n,
        })
    return out


def reference_rows():
    con = sqlite3.connect(f"file:{REFERENCE_DB}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute("SELECT * FROM sales")]
    finally:
        con.close()


def looks_like_error(result):
    """A returned (not raised) result that reports an error instead of results."""
    if not isinstance(result, dict):
        return False
    if isinstance(result.get("statusCode"), int) and result["statusCode"] >= 400:
        return True
    return any(k in result for k in ("error", "errorMessage", "message")) and not result.get("results")


def strict_query(model, session, settings, save_dir):
    lambda_client = session.client("lambda", config=LAMBDA_CLIENT_CONFIG)
    bucket = settings["bucket"]
    rows = reference_rows()
    results = []
    for test in json.loads(STRICT_REQUESTS.read_text(encoding="utf-8")):
        name, request = test["name"], test["request"]
        event = {"bucket": bucket, "db_key": "reference/sales_10k.db", **request}
        outcome, result = invoke_raw(lambda_client, f"tlq-query-{model}", event)
        (save_dir / f"{name}_response.json").write_text(
            json.dumps({"outcome": outcome, "result": result}, indent=2), encoding="utf-8")

        if test.get("expect_error"):
            if outcome == "raised":
                results.append((name, "Pass", f"rejected: raised {short(result, 100)}"))
            elif outcome == "ok" and looks_like_error(result):
                results.append((name, "Pass", f"rejected: returned {short(result, 100)}"))
            elif outcome == "crashed":
                results.append((name, "Fail", f"crashed instead of rejecting: {short(result, 100)}"))
            else:
                results.append((name, "Fail", f"not rejected: returned {short(result, 100)}"))
            continue

        if outcome != "ok":
            results.append((name, "Fail", f"the function {outcome}: {short(result, 150)}"))
            continue
        expected_path = save_dir / f"{name}_expected.json"
        output_path = save_dir / f"{name}_output.json"
        expected_path.write_text(json.dumps(expected_query(request, rows), indent=2), encoding="utf-8")
        output_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
        try:
            check.check_query(str(output_path), str(expected_path), ordered=False)
            results.append((name, "Pass", ""))
        except check.Mismatch as m:
            results.append((name, "Fail", " ".join(str(m).split())))
    return results


# --- Main -----------------------------------------------------------------------

def main(argv):
    log = "--log" in argv
    args = [a for a in argv if a != "--log"]
    if len(args) != 3 or args[0] not in ("load", "query") or args[1] not in MODELS + ("all",):
        sys.exit(__doc__)
    function, which, version = args
    if not REFERENCE_DB.exists():
        sys.exit(f"Missing {REFERENCE_DB.relative_to(REPO)}: copy Sopheanith's sales_10k.db there")
    settings = load_settings()
    session = aws_session(settings)

    rows_out = []
    for model in (MODELS if which == "all" else (which,)):
        save_dir = RUNS_DIR / model / "strict"
        save_dir.mkdir(parents=True, exist_ok=True)
        print(f"{function} {version} on {model}:", flush=True)
        started = time.perf_counter()
        results = (strict_load if function == "load" else strict_query)(model, session, settings, save_dir)
        for check_name, result, detail in results:
            print(f"  {result:4}  {check_name}{': ' + detail if detail else ''}")
            rows_out.append([date.today().isoformat(), function, version, model, check_name, result, detail])
        print(f"  ({time.perf_counter() - started:.0f} s, files in {save_dir.relative_to(REPO)})")

    passed = sum(r[5] == "Pass" for r in rows_out)
    print(f"\n{passed} of {len(rows_out)} checks passed")
    if log:
        new = not RESULTS_FILE.exists()
        with open(RESULTS_FILE, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f, lineterminator="\n")
            if new:
                writer.writerow(RESULTS_HEADER)
            writer.writerows(rows_out)
        print(f"added to {RESULTS_FILE.name}")
    else:
        print("(add --log to save these to strict_results.csv)")
    return 0 if passed == len(rows_out) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
