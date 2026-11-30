import json
import logging
import math
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

import boto3
from botocore.exceptions import BotoCoreError, ClientError


LOGGER = logging.getLogger(__name__)
DOWNLOAD_CHUNK_SIZE = 1024 * 1024
UPLOAD_PART_SIZE = 8 * 1024 * 1024
LAMBDA_RESPONSE_LIMIT = 6 * 1024 * 1024

COLUMNS = frozenset({
    "region", "country", "item_type", "sales_channel", "order_priority",
    "order_date", "order_id", "ship_date", "units_sold", "unit_price",
    "unit_cost", "total_revenue", "total_cost", "total_profit",
    "order_processing_time", "gross_margin",
})

AGGREGATIONS = (
    "AVG(order_processing_time) AS avg_order_processing_time",
    "AVG(gross_margin) * 100.0 AS avg_gross_margin_pct",
    "AVG(units_sold) AS avg_units_sold",
    "MAX(units_sold) AS max_units_sold",
    "MIN(units_sold) AS min_units_sold",
    "SUM(units_sold) AS total_units_sold",
    "SUM(total_revenue) AS total_revenue",
    "SUM(total_profit) AS total_profit",
    "COUNT(*) AS number_of_orders",
)


def _required_string(event, name, *, object_key=False):
    value = event.get(name)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be a nonempty string.")
    if object_key and len(value.encode("utf-8")) > 1024:
        raise ValueError(f"{name} must be at most 1024 UTF-8 bytes.")
    return value


def _column(name):
    if not isinstance(name, str) or name not in COLUMNS:
        raise ValueError(f"Unknown sales column: {name!r}")
    return f'"{name}"'


def _aggregation_query(group_by, filters):
    if not isinstance(group_by, list):
        raise ValueError("group_by must be a list of column names.")
    groups = [_column(name) for name in group_by]
    if len(groups) != len(set(groups)):
        raise ValueError("group_by must not contain duplicate columns.")
    if not isinstance(filters, dict):
        raise ValueError("filters must be an object.")

    conditions = []
    parameters = []
    for name, value in filters.items():
        column = _column(name)
        if value is None:
            conditions.append(f"{column} IS NULL")
            continue
        if type(value) not in (str, int, float, bool):
            raise ValueError(f"Filter for {name!r} must be a JSON scalar.")
        if type(value) is int and not -(2**63) <= value < 2**63:
            raise ValueError(f"Integer filter for {name!r} is out of range.")
        if type(value) is float and not math.isfinite(value):
            raise ValueError(f"Numeric filter for {name!r} must be finite.")
        if isinstance(value, str):
            value.encode("utf-8")  # Reject strings SQLite cannot bind.
        conditions.append(f"{column} = ?")
        parameters.append(value)

    sql = "SELECT " + ", ".join([*groups, *AGGREGATIONS]) + " FROM sales"
    if conditions:
        sql += " WHERE " + " AND ".join(conditions)
    if groups:
        sql += " GROUP BY " + ", ".join(groups)
    return sql, parameters


def _download_database(s3, bucket, key, path):
    response = s3.get_object(Bucket=bucket, Key=key)
    with closing(response["Body"]) as body:
        expected_size = response["ContentLength"]
        if expected_size > shutil.disk_usage(path.parent).free:
            raise RuntimeError("The SQLite database does not fit in /tmp.")

        received = 0
        with path.open("xb") as local_file:
            for chunk in body.iter_chunks(chunk_size=DOWNLOAD_CHUNK_SIZE):
                received += len(chunk)
                if received > expected_size:
                    raise RuntimeError("The S3 database exceeded its declared size.")
                local_file.write(chunk)

        if received != expected_size:
            raise RuntimeError("The S3 database download was incomplete.")


def _write_full_results(s3, bucket, key, cursor):
    columns = tuple(field[0] for field in cursor.description)
    encoder = json.JSONEncoder(
        ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    buffer = bytearray(b"[")
    upload_id = None
    parts = []
    rows_returned = 0
    destination = {"Bucket": bucket, "Key": key}

    def upload_part():
        part_number = len(parts) + 1
        response = s3.upload_part(
            **destination,
            UploadId=upload_id,
            PartNumber=part_number,
            Body=bytes(buffer),
        )
        parts.append({"PartNumber": part_number, "ETag": response["ETag"]})
        buffer.clear()

    try:
        for row in cursor:
            if rows_returned:
                buffer.extend(b",")
            buffer.extend(encoder.encode(dict(zip(columns, row))).encode("utf-8"))
            rows_returned += 1

            if len(buffer) >= UPLOAD_PART_SIZE:
                if upload_id is None:
                    response = s3.create_multipart_upload(
                        **destination, ContentType="application/json"
                    )
                    upload_id = response["UploadId"]
                upload_part()

        buffer.extend(b"]")
        if upload_id is None:
            s3.put_object(
                **destination, ContentType="application/json", Body=bytes(buffer)
            )
        else:
            upload_part()  # Only the final part may be smaller than 5 MiB.
            s3.complete_multipart_upload(
                **destination, UploadId=upload_id, MultipartUpload={"Parts": parts}
            )
            upload_id = None

        return {"output_key": key, "rows_returned": rows_returned}
    finally:
        if upload_id is not None:
            try:
                s3.abort_multipart_upload(**destination, UploadId=upload_id)
            except Exception:
                LOGGER.warning("Could not abort the S3 multipart upload.", exc_info=True)


def _aggregation_results(cursor):
    columns = tuple(field[0] for field in cursor.description)
    results = []
    response_size = len('{"results": []}')
    # ASCII escaping and default separators give a conservative size estimate.
    encoder = json.JSONEncoder(ensure_ascii=True, allow_nan=False)

    for row in cursor:
        result = dict(zip(columns, row))
        response_size += len(encoder.encode(result)) + (2 if results else 0)
        if response_size > LAMBDA_RESPONSE_LIMIT:
            raise ValueError(
                "Aggregation exceeds the Lambda response limit. "
                "Use narrower filters or fewer grouping columns."
            )
        results.append(result)

    return {"results": results}


def lambda_handler(event, context):
    if not isinstance(event, dict):
        raise ValueError("The event must be a JSON object.")

    bucket = _required_string(event, "bucket")
    db_key = _required_string(event, "db_key", object_key=True)
    select_all = event.get("select_all", False)
    if type(select_all) is not bool:
        raise ValueError("select_all must be a boolean.")

    # Validate query options even when select_all overrides them.
    sql, parameters = _aggregation_query(
        event.get("group_by", []), event.get("filters", {})
    )
    if select_all:
        output_key = _required_string(event, "output_key", object_key=True)
        if output_key == db_key:
            raise ValueError("output_key must not overwrite the source database.")

    try:
        s3 = boto3.client("s3")
        with tempfile.TemporaryDirectory(prefix="sales-", dir="/tmp") as directory:
            db_path = Path(directory) / "sales.db"
            _download_database(s3, bucket, db_key, db_path)

            # The S3 object must be a standalone snapshot with any WAL checkpointed.
            # Open the private, unchanged copy without creating journal sidecars.
            uri = db_path.as_uri() + "?mode=ro&immutable=1"
            os.environ["SQLITE_TMPDIR"] = "/tmp"
            with closing(sqlite3.connect(uri, uri=True)) as connection:
                connection.execute("PRAGMA query_only = ON")
                connection.execute("PRAGMA trusted_schema = OFF")
                connection.execute("PRAGMA temp_store = FILE")

                if select_all:
                    with closing(connection.execute("SELECT * FROM sales")) as cursor:
                        return _write_full_results(s3, bucket, output_key, cursor)

                with closing(connection.execute(sql, parameters)) as cursor:
                    return _aggregation_results(cursor)
    except sqlite3.Error as exc:
        raise RuntimeError(f"SQLite database access failed: {exc}") from exc
    except (BotoCoreError, ClientError) as exc:
        raise RuntimeError(f"S3 transfer failed: {exc}") from exc
    except OSError as exc:
        raise RuntimeError(f"Temporary database file access failed: {exc}") from exc
