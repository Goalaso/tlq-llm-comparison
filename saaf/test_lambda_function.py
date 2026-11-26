"""Hand-written Transform for testing your setup before any model code runs.

It runs the reference Transform inside Lambda, so it should pass check.py.
Use it on the 10k file only: the reference script holds every row in memory
and isn't meant for the 1M file.

Zip these four files together (this one renamed to lambda_function.py):
  saaf/saaf_wrapper.py, saaf/Inspector.py, reference/make_transform_reference.py,
  saaf/test_lambda_function.py -> lambda_function.py
upload the zip to one of your tlq-transform-* functions, then run:
  python reference/run_check.py transform <model> v0 --sizes 10k
A PASS means the wrapper, SAAF, your role's S3 access and the check scripts
all work. Upload the real model code afterwards.
"""
import boto3

import make_transform_reference

s3 = boto3.client("s3")


def lambda_handler(event, context):
    source, target = "/tmp/input.csv", "/tmp/output.csv"
    s3.download_file(event["bucket"], event["input_key"], source)
    rows_in, rows_out = make_transform_reference.main(source, target)
    s3.upload_file(target, event["bucket"], event["output_key"])
    return {"output_key": event["output_key"], "rows_in": rows_in, "rows_out": rows_out}
