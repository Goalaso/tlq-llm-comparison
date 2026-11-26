"""Build the Transform reference output from a raw sales CSV.

Follows the "Transformed CSV" spec in the TLQ LLM Testing Protocol:
  - columns: the 14 input columns in input order with input names, then
    Order Processing Time, then Gross Margin
  - Order Priority: L->Low, M->Medium, H->High, C->Critical
  - Order Processing Time: whole days from Order Date to Ship Date
  - Order Date and Ship Date: read as M/D/YYYY, written as YYYY-MM-DD
  - Gross Margin: Total Profit / Total Revenue as an unrounded fraction,
    0 when Total Revenue is 0
  - duplicate Order ID: keep the first occurrence in file order, drop the rest
  - comma-separated, one header row, UTF-8, no index column

The code is kept deliberately plain so it can be checked by hand. Before
using the output, compare at least 10 rows against the input yourself.

Usage:
  python make_transform_reference.py ../data/sales_10k.csv transformed_sales_10k.csv
"""
import csv
import sys
from datetime import datetime

PRIORITY = {"L": "Low", "M": "Medium", "H": "High", "C": "Critical"}
DATE_FORMAT = "%m/%d/%Y"  # accepts 1/5/2014 as well as 01/05/2014


def transform_row(row):
    out = dict(row)

    out["Order Priority"] = PRIORITY[row["Order Priority"]]

    order_date = datetime.strptime(row["Order Date"], DATE_FORMAT)
    ship_date = datetime.strptime(row["Ship Date"], DATE_FORMAT)
    out["Order Date"] = order_date.strftime("%Y-%m-%d")
    out["Ship Date"] = ship_date.strftime("%Y-%m-%d")
    out["Order Processing Time"] = (ship_date - order_date).days

    revenue = float(row["Total Revenue"])
    profit = float(row["Total Profit"])
    out["Gross Margin"] = profit / revenue if revenue != 0 else 0

    return out


def main(input_path, output_path):
    with open(input_path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        input_columns = reader.fieldnames
        rows = list(reader)

    if len(input_columns) != 14:
        sys.exit(f"Expected 14 input columns, found {len(input_columns)}: {input_columns}")

    seen = set()
    output_rows = []
    duplicates = 0
    for row in rows:
        order_id = row["Order ID"]
        if order_id in seen:
            duplicates += 1
            continue
        seen.add(order_id)
        output_rows.append(transform_row(row))

    output_columns = input_columns + ["Order Processing Time", "Gross Margin"]
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=output_columns)
        writer.writeheader()
        writer.writerows(output_rows)

    print(f"rows_in={len(rows)} rows_out={len(output_rows)} duplicates_dropped={duplicates}")
    print(f"wrote {output_path}")
    return len(rows), len(output_rows)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
