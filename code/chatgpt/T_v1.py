import csv
import tempfile
from datetime import date
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import boto3


S3 = boto3.client("s3")

PRIORITIES = {
    "L": "Low",
    "M": "Medium",
    "H": "High",
    "C": "Critical",
}


def parse_date(value: str) -> date:
    month, day, year = map(int, value.split("/"))
    return date(year, month, day)


def gross_margin(profit_text: str, revenue_text: str) -> str:
    revenue = Decimal(revenue_text)
    if revenue.is_zero():
        return "0"

    ratio = Fraction(Decimal(profit_text)) / Fraction(revenue)
    numerator = ratio.numerator
    denominator = ratio.denominator

    if denominator == 1:
        return str(numerator)

    # A reduced fraction has a finite decimal expansion only if its
    # denominator has no prime factors other than 2 and 5.
    twos = (denominator & -denominator).bit_length() - 1
    remainder = denominator >> twos
    fives = 0
    while remainder % 5 == 0:
        remainder //= 5
        fives += 1

    if remainder != 1:
        # Use exact fraction notation rather than round a repeating decimal.
        return f"{numerator}/{denominator}"

    places = max(twos, fives)
    scaled = abs(numerator) * (2 ** (places - twos)) * (5 ** (places - fives))
    digits = str(scaled).zfill(places + 1)
    sign = "-" if numerator < 0 else ""
    return f"{sign}{digits[:-places]}.{digits[-places:]}"


def lambda_handler(event, context):
    bucket = event["bucket"]
    input_key = event["input_key"]
    output_key = event["output_key"]

    rows_in = 0
    rows_out = 0
    seen_order_ids = set()

    with tempfile.TemporaryDirectory(dir="/tmp") as temp_dir:
        input_path = Path(temp_dir) / "input.csv"
        output_path = Path(temp_dir) / "output.csv"

        S3.download_file(bucket, input_key, str(input_path))

        with (
            input_path.open("r", encoding="utf-8-sig", newline="") as source,
            output_path.open("w", encoding="utf-8", newline="") as destination,
        ):
            reader = csv.reader(source)
            writer = csv.writer(destination)

            header = next(reader)
            writer.writerow(header + ["Order Processing Time", "Gross Margin"])

            for row in reader:
                if not row:
                    continue

                rows_in += 1
                order_id = int(row[6])
                if order_id in seen_order_ids:
                    continue
                seen_order_ids.add(order_id)

                order_date = parse_date(row[5])
                ship_date = parse_date(row[7])

                row[4] = PRIORITIES[row[4]]
                row[5] = order_date.isoformat()
                row[7] = ship_date.isoformat()
                row.append((ship_date - order_date).days)
                row.append(gross_margin(row[13], row[11]))

                writer.writerow(row)
                rows_out += 1

        S3.upload_file(
            str(output_path),
            bucket,
            output_key,
            ExtraArgs={"ContentType": "text/csv; charset=utf-8"},
        )

    return {
        "output_key": output_key,
        "rows_in": rows_in,
        "rows_out": rows_out,
    }
