import csv
import os
import sqlite3
import tempfile
import boto3

s3 = boto3.client("s3")

CREATE_TABLE_SQL = """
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

INSERT_SQL = """
INSERT INTO sales (
    region, country, item_type, sales_channel, order_priority,
    order_date, order_id, ship_date, units_sold, unit_price,
    unit_cost, total_revenue, total_cost, total_profit,
    order_processing_time, gross_margin
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


def lambda_handler(event, context):
    bucket = event["bucket"]
    input_key = event["input_key"]
    db_key = event["db_key"]

    with tempfile.TemporaryDirectory(dir="/tmp") as tmpdir:
        csv_path = os.path.join(tmpdir, "input.csv")
        db_path = os.path.join(tmpdir, "sales.db")

        s3.download_file(bucket, input_key, csv_path)

        conn = sqlite3.connect(db_path)
        try:
            conn.execute("PRAGMA journal_mode = OFF")
            conn.execute("PRAGMA synchronous = OFF")
            conn.execute("PRAGMA temp_store = MEMORY")
            conn.execute("PRAGMA cache_size = -131072")
            conn.execute(CREATE_TABLE_SQL)

            with open(csv_path, mode="r", encoding="utf-8-sig", newline="") as f:
                reader = csv.reader(f)
                next(reader, None)

                batch = []
                batch_size = 50000
                with conn:
                    for row in reader:
                        if not row:
                            continue
                        batch.append((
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
                        ))
                        if len(batch) >= batch_size:
                            conn.executemany(INSERT_SQL, batch)
                            batch.clear()
                    if batch:
                        conn.executemany(INSERT_SQL, batch)
                        batch.clear()

            rows_loaded = conn.execute("SELECT COUNT(*) FROM sales").fetchone()[0]
        finally:
            conn.close()

        s3.upload_file(db_path, bucket, db_key)

    return {"db_key": db_key, "rows_loaded": rows_loaded}
