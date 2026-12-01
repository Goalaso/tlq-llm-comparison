import csv
import itertools
import os
import sqlite3
import uuid

import boto3

s3 = boto3.client("s3")

COLUMNS = [
    "region", "country", "item_type", "sales_channel", "order_priority",
    "order_date", "order_id", "ship_date", "units_sold", "unit_price",
    "unit_cost", "total_revenue", "total_cost", "total_profit",
    "order_processing_time", "gross_margin",
]

CREATE_SQL = """
CREATE TABLE sales (
    region TEXT,
    country TEXT,
    item_type TEXT,
    sales_channel TEXT,
    order_priority TEXT,
    order_date TEXT,
    order_id INTEGER PRIMARY KEY,
    ship_date TEXT,
    units_sold INTEGER,
    unit_price REAL,
    unit_cost REAL,
    total_revenue REAL,
    total_cost REAL,
    total_profit REAL,
    order_processing_time INTEGER,
    gross_margin REAL
)
"""

INSERT_SQL = "INSERT INTO sales ({}) VALUES ({})".format(
    ", ".join(COLUMNS), ", ".join("?" * len(COLUMNS))
)

BATCH_SIZE = 50000


def _to_int(s):
    s = s.strip()
    if s == "":
        return None
    try:
        return int(s)
    except ValueError:
        return int(float(s))


def _to_float(s):
    s = s.strip()
    if s == "":
        return None
    return float(s)


def _convert(row):
    return (
        row[0], row[1], row[2], row[3], row[4], row[5],
        _to_int(row[6]),
        row[7],
        _to_int(row[8]),
        _to_float(row[9]),
        _to_float(row[10]),
        _to_float(row[11]),
        _to_float(row[12]),
        _to_float(row[13]),
        _to_int(row[14]),
        _to_float(row[15]),
    )


def _rows(reader):
    ncols = len(COLUMNS)
    for line_no, row in enumerate(reader, start=2):
        if not row:
            continue
        if len(row) != ncols:
            if len(row) == 1 and row[0].strip() == "":
                continue
            raise ValueError(
                "Row %d has %d columns, expected %d" % (line_no, len(row), ncols)
            )
        yield _convert(row)


def lambda_handler(event, context):
    bucket = event["bucket"]
    input_key = event["input_key"]
    db_key = event["db_key"]

    uid = uuid.uuid4().hex
    csv_path = "/tmp/input_%s.csv" % uid
    db_path = "/tmp/sales_%s.db" % uid

    try:
        s3.download_file(bucket, input_key, csv_path)

        conn = sqlite3.connect(db_path)
        try:
            conn.execute("PRAGMA journal_mode = OFF")
            conn.execute("PRAGMA synchronous = OFF")
            conn.execute("PRAGMA cache_size = -200000")
            conn.execute("PRAGMA temp_store = MEMORY")
            conn.execute("PRAGMA locking_mode = EXCLUSIVE")
            conn.execute(CREATE_SQL)

            with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
                reader = csv.reader(f)
                next(reader, None)  # header
                gen = _rows(reader)
                conn.execute("BEGIN")
                while True:
                    batch = list(itertools.islice(gen, BATCH_SIZE))
                    if not batch:
                        break
                    conn.executemany(INSERT_SQL, batch)
                conn.commit()

            rows_loaded = conn.execute("SELECT COUNT(*) FROM sales").fetchone()[0]
        finally:
            conn.close()

        # CSV no longer needed; free space before upload
        if os.path.exists(csv_path):
            os.remove(csv_path)

        s3.upload_file(db_path, bucket, db_key)

        return {"db_key": db_key, "rows_loaded": rows_loaded}
    finally:
        for p in (csv_path, db_path, db_path + "-journal", db_path + "-wal", db_path + "-shm"):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass
