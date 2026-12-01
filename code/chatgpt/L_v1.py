import csv
import io
import os
import sqlite3
import tempfile
from contextlib import closing

import boto3


S3 = boto3.client("s3")

CSV_HEADER = [
    "Region",
    "Country",
    "Item Type",
    "Sales Channel",
    "Order Priority",
    "Order Date",
    "Order ID",
    "Ship Date",
    "Units Sold",
    "Unit Price",
    "Unit Cost",
    "Total Revenue",
    "Total Cost",
    "Total Profit",
    "Order Processing Time",
    "Gross Margin",
]

CREATE_SALES = """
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

INSERT_SALE = """
INSERT INTO sales (
    region, country, item_type, sales_channel, order_priority, order_date,
    order_id, ship_date, units_sold, unit_price, unit_cost, total_revenue,
    total_cost, total_profit, order_processing_time, gross_margin
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


class S3RawReader(io.RawIOBase):
    """Adapt an S3 response body for buffered text decoding."""

    def __init__(self, body):
        super().__init__()
        self._body = body

    def readable(self):
        return True

    def readinto(self, buffer):
        chunk = self._body.read(len(buffer))
        size = len(chunk)
        buffer[:size] = chunk
        return size


def sales_rows(reader):
    for row in reader:
        if len(row) != len(CSV_HEADER):
            raise ValueError(
                f"CSV line {reader.line_num}: expected {len(CSV_HEADER)} "
                f"fields, got {len(row)}"
            )

        try:
            sale = (
                row[0],
                row[1],
                row[2],
                row[3],
                row[4],
                row[5],
                int(row[6]),
                row[7],
                int(row[8]),
                float(row[9]),
                float(row[10]),
                float(row[11]),
                float(row[12]),
                float(row[13]),
                int(row[14]),
                float(row[15]),
            )
        except ValueError as exc:
            raise ValueError(
                f"CSV line {reader.line_num}: invalid numeric value"
            ) from exc

        yield sale


def lambda_handler(event, context):
    bucket = event["bucket"]
    input_key = event["input_key"]
    db_key = event["db_key"]

    with tempfile.TemporaryDirectory(prefix="sales-", dir="/tmp") as work_dir:
        db_path = os.path.join(work_dir, "sales.db")

        with closing(sqlite3.connect(db_path)) as db:
            # This scratch database is discarded on failure and uploaded only
            # after a successful commit and close, so no rollback journal is needed.
            db.execute("PRAGMA journal_mode = OFF")
            db.execute("PRAGMA synchronous = OFF")
            db.execute("PRAGMA cache_size = -262144")

            db.execute("BEGIN")
            db.execute(CREATE_SALES)

            response = S3.get_object(Bucket=bucket, Key=input_key)
            with closing(response["Body"]) as body:
                buffered = io.BufferedReader(S3RawReader(body), buffer_size=1024 * 1024)
                with io.TextIOWrapper(
                    buffered, encoding="utf-8-sig", newline=""
                ) as csv_file:
                    reader = csv.reader(csv_file, strict=True)
                    if next(reader, None) != CSV_HEADER:
                        raise ValueError("CSV header does not match the expected columns")

                    db.executemany(INSERT_SALE, sales_rows(reader))

            db.commit()
            rows_loaded = db.execute("SELECT COUNT(*) FROM sales").fetchone()[0]

        S3.upload_file(db_path, bucket, db_key)

    return {"db_key": db_key, "rows_loaded": rows_loaded}
