import csv
import os
import tempfile
from datetime import date

import boto3

s3 = boto3.client("s3")

PRIORITY_MAP = {
    "L": "Low",
    "M": "Medium",
    "H": "High",
    "C": "Critical",
}


def lambda_handler(event, context):
    bucket = event["bucket"]
    input_key = event["input_key"]
    output_key = event["output_key"]

    in_fd, in_path = tempfile.mkstemp(dir="/tmp", suffix=".csv")
    out_fd, out_path = tempfile.mkstemp(dir="/tmp", suffix=".csv")
    os.close(in_fd)
    os.close(out_fd)

    rows_in = 0
    rows_out = 0

    try:
        s3.download_file(bucket, input_key, in_path)

        seen_order_ids = set()
        date_cache = {}

        def parse_date(value):
            cached = date_cache.get(value)
            if cached is not None:
                return cached
            month_str, day_str, year_str = value.strip().split("/")
            dt = date(int(year_str), int(month_str), int(day_str))
            result = (dt.isoformat(), dt.toordinal())
            if len(date_cache) < 100000:
                date_cache[value] = result
            return result

        with (
            open(in_path, "r", encoding="utf-8", newline="") as in_file,
            open(out_path, "w", encoding="utf-8", newline="") as out_file,
        ):
            reader = csv.reader(in_file)
            writer = csv.writer(out_file, lineterminator="\n")

            header = next(reader, None)
            if header is not None:
                writer.writerow(header + ["Order Processing Time", "Gross Margin"])

            for row in reader:
                if not row:
                    continue
                rows_in += 1

                order_id = int(row[6])
                if order_id in seen_order_ids:
                    continue
                seen_order_ids.add(order_id)

                row[4] = PRIORITY_MAP[row[4]]

                order_iso, order_ord = parse_date(row[5])
                ship_iso, ship_ord = parse_date(row[7])
                row[5] = order_iso
                row[7] = ship_iso

                processing_time = ship_ord - order_ord

                total_revenue = float(row[11])
                gross_margin = 0 if total_revenue == 0.0 else float(row[13]) / total_revenue

                row.append(processing_time)
                row.append(gross_margin)
                writer.writerow(row)
                rows_out += 1

        s3.upload_file(out_path, bucket, output_key)
    finally:
        for path in (in_path, out_path):
            try:
                os.remove(path)
            except OSError:
                pass

    return {
        "output_key": output_key,
        "rows_in": rows_in,
        "rows_out": rows_out,
    }
