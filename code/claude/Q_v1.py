import json
import os
import shutil
import sqlite3
import tempfile

import boto3
from botocore.exceptions import BotoCoreError, ClientError

TABLE_NAME = "sales"

VALID_COLUMNS = (
    "region",
    "country",
    "item_type",
    "sales_channel",
    "order_priority",
    "order_date",
    "order_id",
    "ship_date",
    "units_sold",
    "unit_price",
    "unit_cost",
    "total_revenue",
    "total_cost",
    "total_profit",
    "order_processing_time",
    "gross_margin",
)
VALID_COLUMN_SET = frozenset(VALID_COLUMNS)

AGG_SQL = (
    "AVG(order_processing_time) AS avg_order_processing_time, "
    "AVG(gross_margin) * 100.0 AS avg_gross_margin_pct, "
    "AVG(units_sold) AS avg_units_sold, "
    "MAX(units_sold) AS max_units_sold, "
    "MIN(units_sold) AS min_units_sold, "
    "SUM(units_sold) AS total_units_sold, "
    "SUM(total_revenue) AS total_revenue, "
    "SUM(total_profit) AS total_profit, "
    "COUNT(*) AS number_of_orders"
)

FETCH_BATCH = 10000

_s3_client = None


def _s3():
    global _s3_client
    if _s3_client is None:
        _s3_client = boto3.client("s3")
    return _s3_client


def _validate_event(event):
    if not isinstance(event, dict):
        raise ValueError("Event must be a JSON object")

    bucket = event.get("bucket")
    db_key = event.get("db_key")
    if not isinstance(bucket, str) or not bucket:
        raise ValueError("'bucket' must be a non-empty string")
    if not isinstance(db_key, str) or not db_key:
        raise ValueError("'db_key' must be a non-empty string")

    select_all = event.get("select_all", False)
    if select_all is None:
        select_all = False
    if not isinstance(select_all, bool):
        raise ValueError("'select_all' must be a boolean")

    output_key = event.get("output_key")
    if select_all:
        if not isinstance(output_key, str) or not output_key:
            raise ValueError("'output_key' must be a non-empty string when select_all is true")
        return bucket, db_key, True, output_key, [], {}

    group_by = event.get("group_by")
    if group_by is None:
        group_by = []
    if not isinstance(group_by, list):
        raise ValueError("'group_by' must be a list of column names")
    seen = set()
    clean_group = []
    for col in group_by:
        if not isinstance(col, str) or col not in VALID_COLUMN_SET:
            raise ValueError(f"Unknown group_by column: {col!r}")
        if col not in seen:
            seen.add(col)
            clean_group.append(col)

    filters = event.get("filters")
    if filters is None:
        filters = {}
    if not isinstance(filters, dict):
        raise ValueError("'filters' must be an object mapping column names to values")
    for col, val in filters.items():
        if col not in VALID_COLUMN_SET:
            raise ValueError(f"Unknown filter column: {col!r}")
        if isinstance(val, bool) or not (val is None or isinstance(val, (str, int, float))):
            raise ValueError(f"Invalid filter value for column {col!r}: must be a string, number or null")

    return bucket, db_key, False, output_key, clean_group, filters


def _download_db(bucket, db_key, workdir):
    path = os.path.join(workdir, "sales.db")
    try:
        _s3().download_file(bucket, db_key, path)
    except (ClientError, BotoCoreError) as exc:
        raise RuntimeError(f"Failed to download s3://{bucket}/{db_key}: {exc}") from exc
    except OSError as exc:
        raise RuntimeError(f"Failed to store database locally: {exc}") from exc
    return path


def _open_db(path):
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        conn.execute("PRAGMA query_only = ON")
        conn.execute("PRAGMA cache_size = -65536")
        # Verify it's a readable database containing the sales table
        conn.execute(f"SELECT 1 FROM {TABLE_NAME} LIMIT 1").fetchall()
        return conn
    except sqlite3.Error as exc:
        raise RuntimeError(f"Failed to open SQLite database: {exc}") from exc


def _run_aggregation(conn, group_by, filters):
    select_cols = ""
    if group_by:
        select_cols = ", ".join(f'"{c}"' for c in group_by) + ", "
    sql = f"SELECT {select_cols}{AGG_SQL} FROM {TABLE_NAME}"

    params = []
    conditions = []
    for col, val in filters.items():
        if val is None:
            conditions.append(f'"{col}" IS NULL')
        else:
            conditions.append(f'"{col}" = ?')
            params.append(val)
    if conditions:
        sql += " WHERE " + " AND ".join(conditions)
    if group_by:
        grp = ", ".join(f'"{c}"' for c in group_by)
        sql += f" GROUP BY {grp} ORDER BY {grp}"

    try:
        cur = conn.execute(sql, params)
        names = [d[0] for d in cur.description]
        results = [dict(zip(names, row)) for row in cur.fetchall()]
    except sqlite3.Error as exc:
        raise RuntimeError(f"Database query failed: {exc}") from exc
    return {"results": results}


def _run_select_all(conn, bucket, output_key, workdir):
    out_path = os.path.join(workdir, "output.json")
    count = 0
    try:
        cur = conn.execute(f"SELECT * FROM {TABLE_NAME}")
        names = [d[0] for d in cur.description]
        with open(out_path, "w", encoding="utf-8") as f:
            f.write("[")
            first = True
            while True:
                rows = cur.fetchmany(FETCH_BATCH)
                if not rows:
                    break
                chunk = []
                for row in rows:
                    chunk.append(json.dumps(dict(zip(names, row))))
                count += len(rows)
                if not first:
                    f.write(",")
                f.write(",".join(chunk))
                first = False
            f.write("]")
    except sqlite3.Error as exc:
        raise RuntimeError(f"Database query failed: {exc}") from exc
    except OSError as exc:
        raise RuntimeError(f"Failed to write results locally: {exc}") from exc

    try:
        _s3().upload_file(
            out_path,
            bucket,
            output_key,
            ExtraArgs={"ContentType": "application/json"},
        )
    except (ClientError, BotoCoreError) as exc:
        raise RuntimeError(f"Failed to upload results to s3://{bucket}/{output_key}: {exc}") from exc

    return {"output_key": output_key, "rows_returned": count}


def lambda_handler(event, context):
    bucket, db_key, select_all, output_key, group_by, filters = _validate_event(event)

    workdir = tempfile.mkdtemp(prefix="sales_", dir="/tmp")
    conn = None
    try:
        db_path = _download_db(bucket, db_key, workdir)
        conn = _open_db(db_path)
        if select_all:
            return _run_select_all(conn, bucket, output_key, workdir)
        return _run_aggregation(conn, group_by, filters)
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
        shutil.rmtree(workdir, ignore_errors=True)
