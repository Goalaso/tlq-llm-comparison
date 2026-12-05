import csv
import datetime
import os
import uuid

import boto3

s3 = boto3.client("s3")

PRIORITY = {"L": "Low", "M": "Medium", "H": "High", "C": "Critical"}


def _parse_date(s):
    m, d, y = s.strip().split("/")
    return datetime.date(int(y), int(m), int(d))


def lambda_handler(event, context):
    bucket = event["bucket"]
    input_key = event["input_key"]
    output_key = event["output_key"]

    uid = uuid.uuid4().hex
    in_path = "/tmp/in_%s.csv" % uid
    out_path = "/tmp/out_%s.csv" % uid

    rows_in = 0
    rows_out = 0

    try:
        s3.download_file(bucket, input_key, in_path)

        seen = set()
        add_seen = seen.add
        priority_get = PRIORITY.get
        date_cls = datetime.date

        with open(in_path, "r", encoding="utf-8-sig", newline="") as fin, \
                open(out_path, "w", encoding="utf-8", newline="") as fout:
            reader = csv.reader(fin)
            writer = csv.writer(fout, lineterminator="\n")

            header = next(reader, None)
            if header is None:
                writer.writerow([])
            else:
                writer.writerow(header + ["Order Processing Time", "Gross Margin"])

            buf = []
            for row in reader:
                if not row:
                    continue
                rows_in += 1

                raw_id = row[6]
                try:
                    key = int(raw_id.strip())
                except ValueError:
                    key = raw_id.strip()
                if key in seen:
                    continue
                add_seen(key)

                om, od, oy = row[5].strip().split("/")
                sm, sd, sy = row[7].strip().split("/")
                o = date_cls(int(oy), int(om), int(od))
                sh = date_cls(int(sy), int(sm), int(sd))
                days = (sh - o).days

                revenue = float(row[11])
                if revenue == 0:
                    margin = 0
                else:
                    margin = float(row[12 + 1]) / revenue

                row[4] = priority_get(row[4].strip(), row[4])
                row[5] = o.isoformat()
                row[7] = sh.isoformat()
                row.append(days)
                row.append(margin)
                buf.append(row)
                rows_out += 1

                if len(buf) >= 10000:
                    writer.writerows(buf)
                    buf = []

            if buf:
                writer.writerows(buf)

        s3.upload_file(out_path, bucket, output_key,
                       ExtraArgs={"ContentType": "text/csv"})
    finally:
        for p in (in_path, out_path):
            try:
                os.remove(p)
            except OSError:
                pass

    return {"output_key": output_key, "rows_in": rows_in, "rows_out": rows_out}
