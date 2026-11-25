"""Add duplicate Order IDs to a course sales file, the same way the 1M file has them.

The course's 1M-row file has 100,000 duplicate rows (10%): rows 747,905-847,904
are second copies of rows 400,001-500,000. About half of those copies are exact,
and the rest have Order Date and Ship Date both moved 1 day later. The 10k and
100k course files have no duplicates, so this script gives them the same
pattern, scaled to their size, to keep the duplicate rate equal across all three:

  - copies the block of rows from 40% to 50% of the file
  - writes the copies over the rows starting at 74.79% of the file, so the
    row count stays the same (10,000 or 100,000)
  - in a random half of the copies (fixed seed), moves both dates 1 day later

Expected Transform result: rows_out = rows_in - 10%.

Usage:
  python data/add_duplicates.py data/original/sales_10k.csv data/sales_10k.csv
  python data/add_duplicates.py data/original/sales_100k.csv data/sales_100k.csv
"""
import csv
import random
import sys
from datetime import datetime, timedelta

SEED = 562
SOURCE_START = 0.40   # 400,000 / 1,000,000 in the 1M file
COPY_FRACTION = 0.10  # 100,000 / 1,000,000
TARGET_START = 0.747904  # 747,904 / 1,000,000
DATE_FORMAT = "%m/%d/%Y"


def next_day(text):
    d = datetime.strptime(text, DATE_FORMAT) + timedelta(days=1)
    return f"{d.month}/{d.day}/{d.year}"  # M/D/YYYY, no zero padding, like the input


def main(input_path, output_path):
    with open(input_path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        rows = list(reader)

    n = len(rows)
    count = round(n * COPY_FRACTION)
    source = round(n * SOURCE_START)
    target = round(n * TARGET_START)
    order_date = header.index("Order Date")
    ship_date = header.index("Ship Date")

    ids = [r[header.index("Order ID")] for r in rows]
    if len(set(ids)) != n:
        sys.exit(f"{input_path} already has duplicate Order IDs; start from the original course file")

    rng = random.Random(SEED)
    shifted = 0
    for k in range(count):
        copy = list(rows[source + k])
        if rng.random() < 0.5:
            copy[order_date] = next_day(copy[order_date])
            copy[ship_date] = next_day(copy[ship_date])
            shifted += 1
        rows[target + k] = copy

    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\r\n")  # CRLF, like the course files
        writer.writerow(header)
        writer.writerows(rows)

    print(f"rows={n} duplicates={count} (copies of rows {source + 2}-{source + count + 1}, "
          f"written to rows {target + 2}-{target + count + 1}, file line numbers) "
          f"dates_shifted={shifted} exact_copies={count - shifted}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
