import csv
import io
import os
import tempfile
from datetime import date
from decimal import Decimal

import boto3


S3 = boto3.client("s3")

PRIORITIES = {
    "L": "Low",
    "M": "Medium",
    "H": "High",
    "C": "Critical",
}


def parse_date(value):
    month, day, year = map(int, value.split("/"))
    return date(year, month, day)


def gross_margin(profit, revenue):
    revenue_value = float(revenue)
    if revenue_value == 0:
        return "0"

    # Keep the full float representation without rounding to fixed places.
    result = str(float(profit) / revenue_value)
    if "e" in result:
        return format(Decimal(result), "f")
    return result


def lambda_handler(event, context):
    bucket = event["bucket"]
    input_key = event["input_key"]
    output_key = event["output_key"]

    seen_order_ids = set()
    rows_in = 0
    rows_out = 0

    with tempfile.TemporaryDirectory(dir="/tmp") as work_dir:
        output_path = os.path.join(work_dir, "sales.csv")
        body = S3.get_object(Bucket=bucket, Key=input_key)["Body"]

        with (
            io.TextIOWrapper(body, encoding="utf-8-sig", newline="") as source,
            open(output_path, "w", encoding="utf-8", newline="") as destination,
        ):
            reader = csv.reader(source)
            writer = csv.writer(destination, lineterminator="\r\n")

            header = next(reader)
            writer.writerow(header + ["Order Processing Time", "Gross Margin"])

            for rows_in, row in enumerate(reader, start=1):
                order_id = int(row[6])
                if order_id in seen_order_ids:
                    continue
                seen_order_ids.add(order_id)

                order_date = parse_date(row[5])
                ship_date = parse_date(row[7])

                row[4] = PRIORITIES[row[4]]
                row[5] = order_date.isoformat()
                row[7] = ship_date.isoformat()
                row.extend(
                    (
                        (ship_date - order_date).days,
                        gross_margin(row[13], row[11]),
                    )
                )

                writer.writerow(row)
                rows_out += 1

        S3.upload_file(
            output_path,
            bucket,
            output_key,
            ExtraArgs={"ContentType": "text/csv; charset=utf-8"},
        )

    return {
        "output_key": output_key,
        "rows_in": rows_in,
        "rows_out": rows_out,
    }
