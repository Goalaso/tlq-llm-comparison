"""Compare one function's output to its reference and print the first mismatch.

Usage:
  python check.py transform <output.csv> <reference.csv>
  python check.py load      <output.db>  <reference_transformed.csv>
  python check.py query     <output.json> <reference.json> [--ordered]

Prints PASS or FAIL with the first mismatch, and exits 0 on PASS, 1 on FAIL.
Pass rules are the ones in the protocol's "Correctness checking" table.

transform  Same row count as the reference, same columns in the same order,
           and every value equal (numbers within 1e-6). Rows are matched by
           Order ID, since the spec doesn't fix the output row order.
load       Table exists with the agreed name, Order ID is the primary key, and
           row count, SUM(Total Revenue) and COUNT(DISTINCT Order ID) match the
           reference transformed CSV.
query      Same JSON rows as the reference, numbers within 1e-9 relative to the
           expected value (aggregates over many rows pick up rounding error).
           Row order is ignored unless you
           pass --ordered (use it for requests that sort). The output can be a
           JSON array, {"results": [...]}, or a saved SAAF response whose
           "result" holds either of those.
"""
import csv
import json
import math
import sqlite3
import sys

TOLERANCE = 1e-6           # transform values, as the protocol says
REL_TOLERANCE = 1e-9       # query aggregates, relative to the expected value

# DRAFT: must match the "SQLite schema" section of the protocol. Update these
# if the Load owner changes the table or column names.
TABLE = "sales"
ORDER_ID_COLUMN = "order_id"
TOTAL_REVENUE_COLUMN = "total_revenue"


class Mismatch(Exception):
    pass


def to_number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def values_equal(got, expected, relative=False):
    """Numbers compare within TOLERANCE (so "5" equals "5.0"); everything else exactly.

    relative=True uses REL_TOLERANCE scaled by the expected value, for sums and
    averages over many rows. Rounding error there grows with the size of the
    total, but stays far below 1e-9 of it, so a real difference like a total
    rounded to cents still fails.
    """
    g, e = to_number(got), to_number(expected)
    if g is not None and e is not None:
        if math.isnan(g) or math.isnan(e):
            return math.isnan(g) and math.isnan(e)
        limit = REL_TOLERANCE * max(1.0, abs(e)) if relative else TOLERANCE
        return abs(g - e) <= limit
    return got == expected


# --- transform ---------------------------------------------------------------

def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = next(reader, None)
        if header is None:
            raise Mismatch(f"{path} is empty")
        return header, list(reader)


def check_transform(output_path, reference_path):
    out_header, out_rows = read_csv(output_path)
    ref_header, ref_rows = read_csv(reference_path)

    if out_header != ref_header:
        for i, (g, e) in enumerate(zip(out_header, ref_header)):
            if g != e:
                raise Mismatch(f"column {i + 1}: got {g!r}, expected {e!r}")
        raise Mismatch(f"got {len(out_header)} columns, expected {len(ref_header)}: "
                       f"got {out_header}, expected {ref_header}")

    if len(out_rows) != len(ref_rows):
        raise Mismatch(f"got {len(out_rows)} rows, expected {len(ref_rows)}")

    id_index = ref_header.index("Order ID")
    out_by_id = {}
    for line, row in enumerate(out_rows, start=2):
        if len(row) != len(out_header):
            raise Mismatch(f"output line {line} has {len(row)} values, expected {len(out_header)}")
        key = normalize_id(row[id_index])
        if key in out_by_id:
            raise Mismatch(f"Order ID {row[id_index]} appears more than once in the output")
        out_by_id[key] = row

    for ref_row in ref_rows:
        order_id = ref_row[id_index]
        out_row = out_by_id.get(normalize_id(order_id))
        if out_row is None:
            raise Mismatch(f"Order ID {order_id} is in the reference but missing from the output")
        for column, g, e in zip(ref_header, out_row, ref_row):
            if not values_equal(g, e):
                raise Mismatch(f"Order ID {order_id}, column {column!r}: got {g!r}, expected {e!r}")


def normalize_id(value):
    n = to_number(value)
    return int(n) if n is not None and n == int(n) else value


# --- load --------------------------------------------------------------------

def check_load(db_path, reference_csv_path):
    header, rows = read_csv(reference_csv_path)
    id_index = header.index("Order ID")
    revenue_index = header.index("Total Revenue")
    expected_count = len(rows)
    expected_revenue = sum(float(r[revenue_index]) for r in rows)
    expected_distinct = len({normalize_id(r[id_index]) for r in rows})

    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        if TABLE not in tables:
            raise Mismatch(f"no table named {TABLE!r}; tables found: {tables}")

        columns = con.execute(f'PRAGMA table_info("{TABLE}")').fetchall()
        # PRAGMA table_info rows: (cid, name, type, notnull, default, pk)
        names = [c[1] for c in columns]
        primary_key = [c[1] for c in columns if c[5] > 0]
        for needed in (ORDER_ID_COLUMN, TOTAL_REVENUE_COLUMN):
            if needed not in names:
                raise Mismatch(f"table {TABLE!r} has no column {needed!r}; columns: {names}")
        if primary_key != [ORDER_ID_COLUMN]:
            raise Mismatch(f"primary key is {primary_key or 'not set'}, expected [{ORDER_ID_COLUMN!r}]")

        count, revenue, distinct = con.execute(
            f'SELECT COUNT(*), SUM("{TOTAL_REVENUE_COLUMN}"), COUNT(DISTINCT "{ORDER_ID_COLUMN}") '
            f'FROM "{TABLE}"').fetchone()
    finally:
        con.close()

    if count != expected_count:
        raise Mismatch(f"row count: got {count}, expected {expected_count}")
    # A sum over many rows can differ by more than 1e-6 just from rounding,
    # so compare it relative to the total.
    if revenue is None or not values_equal(revenue, expected_revenue, relative=True):
        raise Mismatch(f"SUM({TOTAL_REVENUE_COLUMN}): got {revenue}, expected {expected_revenue}")
    if distinct != expected_distinct:
        raise Mismatch(f"COUNT(DISTINCT {ORDER_ID_COLUMN}): got {distinct}, expected {expected_distinct}")


# --- query -------------------------------------------------------------------

def load_rows(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict) and "result" in data:   # saved SAAF response
        data = data["result"]
    if isinstance(data, dict) and "results" in data:  # grouped query response
        data = data["results"]
    if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
        raise Mismatch(f"{path} is not a list of row objects")
    return data


def sort_key(row):
    parts = []
    for k in sorted(row):
        n = to_number(row[k])
        parts.append((k, "" if n is not None else str(row[k]), round(n, 6) if n is not None else 0))
    return parts


def check_query(output_path, reference_path, ordered):
    out_rows = load_rows(output_path)
    ref_rows = load_rows(reference_path)

    if len(out_rows) != len(ref_rows):
        raise Mismatch(f"got {len(out_rows)} rows, expected {len(ref_rows)}")
    if not ordered:
        out_rows = sorted(out_rows, key=sort_key)
        ref_rows = sorted(ref_rows, key=sort_key)

    for i, (got, expected) in enumerate(zip(out_rows, ref_rows)):
        if set(got) != set(expected):
            missing = sorted(set(expected) - set(got))
            extra = sorted(set(got) - set(expected))
            raise Mismatch(f"row {i + 1}: missing keys {missing}, unexpected keys {extra}")
        for k in sorted(expected):
            if not values_equal(got[k], expected[k], relative=True):
                raise Mismatch(f"row {i + 1}, key {k!r}: got {got[k]!r}, expected {expected[k]!r}"
                               f"\n  full row got:      {got}\n  full row expected: {expected}")


# --- main --------------------------------------------------------------------

def main(argv):
    ordered = "--ordered" in argv
    args = [a for a in argv if a != "--ordered"]
    if len(args) != 3 or args[0] not in ("transform", "load", "query"):
        sys.exit(__doc__)
    function, output_path, reference_path = args

    try:
        if function == "transform":
            check_transform(output_path, reference_path)
        elif function == "load":
            check_load(output_path, reference_path)
        else:
            check_query(output_path, reference_path, ordered)
    except Mismatch as m:
        print(f"FAIL ({function}): {m}")
        return 1
    print(f"PASS ({function})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
