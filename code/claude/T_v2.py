import csv
import os
from datetime import date
from decimal import Decimal

import boto3

s3 = boto3.client("s3")

PRIORITY = {"L": "Low", "M": "Medium", "H": "High", "C": "Critical"}

INPUT_COLUMNS = [
    "Region", "Country", "Item Type", "Sales Channel", "Order Priority",
    "Order Date", "Order ID", "Ship Date", "Units Sold", "Unit Price",
    "Unit Cost", "Total Revenue", "Total Cost", "Total Profit",
]
OUTPUT_COLUMNS = INPUT_COLUMNS + ["Order Processing Time", "Gross Margin"]


def _parse_date(s):
    m, d, y = s.strip().split("/")
    return date(int(y), int(m), int(d))


def _fmt_float(x):
    r = repr(x)
    if "e" in r or "E" in r or "inf" in r or "nan" in r:
        try:
            return format(Decimal(r), "f")
        except Exception:
            return r
    return r


def _to_float(s):
    s = s.strip()
    if not s:
        return 0.0
    return float(s)


def _order_key(s):
    s = s.strip()
    try:
        return int(s)
    except ValueError:
        return s


def lambda_handler(event, context):
    bucket = event["bucket"]
    input_key = event["input_key"]
    output_key = event["output_key"]

    in_path = "/tmp/input.csv"
    out_path = "/tmp/output.csv"

    s3.download_file(bucket, input_key, in_path)

    rows_in = 0
    rows_out = 0
    seen = set()

    try:
        with open(in_path, "r", encoding="utf-8-sig", newline="") as fin, \
                open(out_path, "w", encoding="utf-8", newline="") as fout:
            reader = csv.reader(fin)
            writer = csv.writer(fout, lineterminator="\n")
            writer.writerow(OUTPUT_COLUMNS)

            header = next(reader, None)
            if header is not None:
                names = [h.strip() for h in header]
                idx = {}
                for col in INPUT_COLUMNS:
                    idx[col] = names.index(col) if col in names else INPUT_COLUMNS.index(col)
                i_pri = idx["Order Priority"]
                i_od = idx["Order Date"]
                i_id = idx["Order ID"]
                i_sd = idx["Ship Date"]
                i_rev = idx["Total Revenue"]
                i_prof = idx["Total Profit"]
                order = [idx[c] for c in INPUT_COLUMNS]
                in_order = order == list(range(len(INPUT_COLUMNS)))
                ncols = max(order) + 1

                writerow = writer.writerow
                for row in reader:
                    if not row:
                        continue
                    rows_in += 1
                    if len(row) < ncols:
                        row = row + [""] * (ncols - len(row))

                    key = _order_key(row[i_id])
                    if key in seen:
                        continue
                    seen.add(key)

                    out = row[:len(INPUT_COLUMNS)] if in_order else [row[i] for i in order]
                    # positions within `out` follow INPUT_COLUMNS order
                    p = PRIORITY.get(row[i_pri].strip())
                    if p is not None:
                        out[4] = p

                    proc = ""
                    try:
                        od = _parse_date(row[i_od])
                        out[5] = od.isoformat()
                    except Exception:
                        od = None
                    try:
                        sd = _parse_date(row[i_sd])
                        out[7] = sd.isoformat()
                    except Exception:
                        sd = None
                    if od is not None and sd is not None:
                        proc = (sd - od).days

                    try:
                        rev = _to_float(row[i_rev])
                    except ValueError:
                        rev = 0.0
                    if rev == 0:
                        gm = "0.0"
                    else:
                        try:
                            gm = _fmt_float(_to_float(row[i_prof]) / rev)
                        except ValueError:
                            gm = "0.0"

                    out.append(proc)
                    out.append(gm)
                    writerow(out)
                    rows_out += 1

        s3.upload_file(out_path, bucket, output_key)
    finally:
        for p in (in_path, out_path):
            try:
                os.remove(p)
            except OSError:
                pass

    return {"output_key": output_key, "rows_in": rows_in, "rows_out": rows_out}
