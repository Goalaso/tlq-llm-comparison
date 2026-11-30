import json
import os
import sqlite3
import tempfile
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

VALID_COLUMNS = frozenset(
    {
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
    }
)

MULTIPART_THRESHOLD_BYTES = 10 * 1024 * 1024  # 10 MB
BATCH_SIZE = 10000


def _validate_non_empty_str(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"'{field_name}' must be a non-empty string.")
    return value


def _validate_event(event: Any) -> dict[str, Any]:
    if not isinstance(event, dict):
        raise ValueError("Event must be a JSON object.")

    bucket = _validate_non_empty_str(event.get("bucket"), "bucket")
    db_key = _validate_non_empty_str(event.get("db_key"), "db_key")

    select_all = event.get("select_all", False)
    if not isinstance(select_all, bool):
        raise ValueError("'select_all' must be a boolean.")

    raw_group_by = event.get("group_by")
    raw_filters = event.get("filters")

    if select_all:
        output_key = _validate_non_empty_str(event.get("output_key"), "output_key")
        if raw_group_by:
            raise ValueError("'group_by' cannot be used when 'select_all' is true.")
        if raw_filters:
            raise ValueError("'filters' cannot be used when 'select_all' is true.")
        return {
            "bucket": bucket,
            "db_key": db_key,
            "select_all": True,
            "output_key": output_key,
            "group_by": [],
            "filters": {},
        }

    group_by: list[str] = []
    if raw_group_by is not None:
        if not isinstance(raw_group_by, list):
            raise ValueError("'group_by' must be a list of column names.")
        for col in raw_group_by:
            if not isinstance(col, str) or col not in VALID_COLUMNS:
                raise ValueError(f"Unknown or invalid column in 'group_by': {col!r}")
        group_by = list(dict.fromkeys(raw_group_by))

    filters: dict[str, Any] = {}
    if raw_filters is not None:
        if not isinstance(raw_filters, dict):
            raise ValueError("'filters' must be a dictionary of column names and values.")
        for col, val in raw_filters.items():
            if not isinstance(col, str) or col not in VALID_COLUMNS:
                raise ValueError(f"Unknown or invalid column in 'filters': {col!r}")
            if val is not None and (isinstance(val, bool) or not isinstance(val, (str, int, float))):
                raise ValueError(f"Invalid filter value for column '{col}': {val!r}")
            filters[col] = val

    return {
        "bucket": bucket,
        "db_key": db_key,
        "select_all": False,
        "output_key": None,
        "group_by": group_by,
        "filters": filters,
    }


def _open_readonly_db(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.execute("PRAGMA temp_store = MEMORY")
    return conn


def _run_select_all(
    conn: sqlite3.Connection,
    s3_client: Any,
    bucket: str,
    output_key: str,
) -> dict[str, Any]:
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM sales")
    if cursor.description is None:
        raise RuntimeError("Failed to retrieve columns from 'sales' table.")
    col_names = [desc[0] for desc in cursor.description]

    buffer = bytearray(b"[")
    upload_id: str | None = None
    parts: list[dict[str, Any]] = []
    part_number = 1
    rows_returned = 0
    first_chunk = True

    try:
        while True:
            rows = cursor.fetchmany(BATCH_SIZE)
            if not rows:
                break

            rows_returned += len(rows)
            records = [dict(zip(col_names, row)) for row in rows]
            serialized_items = json.dumps(records)[1:-1]

            if not first_chunk:
                buffer.extend(b", ")
            buffer.extend(serialized_items.encode("utf-8"))
            first_chunk = False

            if len(buffer) >= MULTIPART_THRESHOLD_BYTES:
                if upload_id is None:
                    resp = s3_client.create_multipart_upload(
                        Bucket=bucket,
                        Key=output_key,
                        ContentType="application/json",
                    )
                    upload_id = resp["UploadId"]

                part_resp = s3_client.upload_part(
                    Bucket=bucket,
                    Key=output_key,
                    PartNumber=part_number,
                    UploadId=upload_id,
                    Body=bytes(buffer),
                )
                parts.append({"ETag": part_resp["ETag"], "PartNumber": part_number})
                part_number += 1
                buffer.clear()

        buffer.extend(b"]")

        if upload_id is None:
            s3_client.put_object(
                Bucket=bucket,
                Key=output_key,
                Body=bytes(buffer),
                ContentType="application/json",
            )
        else:
            part_resp = s3_client.upload_part(
                Bucket=bucket,
                Key=output_key,
                PartNumber=part_number,
                UploadId=upload_id,
                Body=bytes(buffer),
            )
            parts.append({"ETag": part_resp["ETag"], "PartNumber": part_number})
            s3_client.complete_multipart_upload(
                Bucket=bucket,
                Key=output_key,
                UploadId=upload_id,
                MultipartUpload={"Parts": parts},
            )
    except Exception:
        if upload_id is not None:
            try:
                s3_client.abort_multipart_upload(
                    Bucket=bucket,
                    Key=output_key,
                    UploadId=upload_id,
                )
            except (ClientError, BotoCoreError):
                pass
        raise

    return {
        "output_key": output_key,
        "rows_returned": rows_returned,
    }


def _run_aggregation(
    conn: sqlite3.Connection,
    group_by: list[str],
    filters: dict[str, Any],
) -> dict[str, Any]:
    select_expressions = [f'"{col}"' for col in group_by]
    select_expressions.extend(
        [
            'AVG("order_processing_time") AS avg_order_processing_time',
            'AVG("gross_margin") * 100.0 AS avg_gross_margin_pct',
            'AVG("units_sold") AS avg_units_sold',
            'MAX("units_sold") AS max_units_sold',
            'MIN("units_sold") AS min_units_sold',
            'SUM("units_sold") AS total_units_sold',
            'SUM("total_revenue") AS total_revenue',
            'SUM("total_profit") AS total_profit',
            "COUNT(*) AS number_of_orders",
        ]
    )

    sql_parts = [f"SELECT {', '.join(select_expressions)} FROM sales"]
    params: list[Any] = []

    if filters:
        where_clauses: list[str] = []
        for col, val in filters.items():
            if val is None:
                where_clauses.append(f'"{col}" IS NULL')
            else:
                where_clauses.append(f'"{col}" = ?')
                params.append(val)
        sql_parts.append(f"WHERE {' AND '.join(where_clauses)}")

    if group_by:
        group_cols = ", ".join(f'"{col}"' for col in group_by)
        sql_parts.append(f"GROUP BY {group_cols}")

    query = " ".join(sql_parts)
    cursor = conn.cursor()
    cursor.execute(query, params)

    if cursor.description is None:
        return {"results": []}

    col_names = [desc[0] for desc in cursor.description]
    results = [dict(zip(col_names, row)) for row in cursor.fetchall()]
    return {"results": results}


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    params = _validate_event(event)
    bucket = params["bucket"]
    db_key = params["db_key"]

    s3_client = boto3.client("s3")
    tmp_fd, tmp_path = tempfile.mkstemp(dir="/tmp", suffix=".db")
    os.close(tmp_fd)

    conn: sqlite3.Connection | None = None
    try:
        try:
            s3_client.download_file(bucket, db_key, tmp_path)
        except (ClientError, BotoCoreError, OSError) as exc:
            raise RuntimeError(
                f"Failed to download database from s3://{bucket}/{db_key}: {exc}"
            ) from exc

        try:
            conn = _open_readonly_db(tmp_path)
            if params["select_all"]:
                try:
                    return _run_select_all(conn, s3_client, bucket, params["output_key"])
                except (ClientError, BotoCoreError) as exc:
                    raise RuntimeError(
                        f"Failed to write query results to s3://{bucket}/{params['output_key']}: {exc}"
                    ) from exc
            return _run_aggregation(conn, params["group_by"], params["filters"])
        except sqlite3.Error as exc:
            raise RuntimeError(f"SQLite database error: {exc}") from exc
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
