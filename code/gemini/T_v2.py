import csv
from datetime import date
import os
import tempfile
import boto3

s3_client = boto3.client("s3")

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
        s3_client.download_file(bucket, input_key, in_path)

        date_cache: dict[str, tuple[str, int]] = {}
        seen_order_ids: set[int] = set()

        def parse_date(date_str: str) -> tuple[str, int]:
            cached = date_cache.get(date_str)
            if cached is not None:
                return cached
            month_s, day_s, year_s = date_str.split("/")
            month = int(month_s)
            day = int(day_s)
            year = int(year_s)
            iso_str = f"{year:04d}-{month:02d}-{day:02d}"
            ordinal = date(year, month, day).toordinal()
            result = (iso_str, ordinal)
            date_cache[date_str] = result
            return result

        with (
            open(in_path, mode="r", encoding="utf-8-sig", newline="") as infile,
            open(out_path, mode="w", encoding="utf-8", newline="") as outfile,
        ):
            reader = csv.reader(infile)
            writer = csv.writer(outfile, lineterminator="\n")

            header = next(reader, None)
            if header is not None:
                writer.writerow(header + ["Order Processing Time", "Gross Margin"])

            for row in reader:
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
                if total_revenue == 0.0:
                    gross_margin = 0
                else:
                    gross_margin = float(row[13]) / total_revenue

                row.append(processing_time)
                row.append(gross_margin)
                writer.writerow(row)
                rows_out += 1

        s3_client.upload_file(out_path, bucket, output_key)
    finally:
        if os.path.exists(in_path):
            os.remove(in_path)
        if os.path.exists(out_path):
            os.remove(out_path)

    return {
        "output_key": output_key,
        "rows_in": rows_in,
        "rows_out": rows_out,
    }
