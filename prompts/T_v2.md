Write an AWS Lambda function in Python that transforms a CSV file of sales records stored in Amazon S3.

## Environment

- Runtime: Python 3.12 on x86_64, with 2048 MB of memory and a 15-minute (900-second) timeout.
- Only the Python standard library and boto3 are available. No other packages can be installed.
- The only writable location is /tmp, which has 1024 MB of space.
- The function must process an input file of 1,000,000 rows (about 125 MB) within the 15-minute limit.

## Handler

- The code must be in a single file named lambda_function.py, with the handler function lambda_handler(event, context).
- The function is invoked with an event like this:

```json
{"bucket": "my-bucket", "input_key": "input/sales_10k.csv", "output_key": "output/sales_10k.csv"}
```

- It reads the CSV file at input_key in the bucket, transforms it, and writes the result to output_key in the same bucket.
- It returns a JSON-serializable dictionary:

```json
{"output_key": "output/sales_10k.csv", "rows_in": 10000, "rows_out": 9000}
```

  rows_in is the number of data rows read (not counting the header), and rows_out is the number of data rows written.

## Input file

The input is a comma-separated file with one header row. The columns, in order, are:

Region, Country, Item Type, Sales Channel, Order Priority, Order Date, Order ID, Ship Date, Units Sold, Unit Price, Unit Cost, Total Revenue, Total Cost, Total Profit

- Order Date and Ship Date are dates in M/D/YYYY format, for example 6/17/2013.
- Order Priority is one of the codes L, M, H or C.
- Order ID is an integer. The same Order ID can appear on more than one row.
- Units Sold is an integer. Unit Price, Unit Cost, Total Revenue, Total Cost and Total Profit are decimal numbers.

## Output file

- Columns, in order: the 14 input columns, in their input order and with their input names, then Order Processing Time, then Gross Margin.
- Order Priority: replace the codes with words: L becomes Low, M becomes Medium, H becomes High, and C becomes Critical.
- Order Processing Time: the number of whole days from Order Date to Ship Date.
- Order Date and Ship Date: write them in YYYY-MM-DD format, for example 6/17/2013 becomes 2013-06-17.
- Gross Margin: Total Profit divided by Total Revenue, as a fraction (for example 0.25, not 25), not rounded. When Total Revenue is 0, Gross Margin is 0.
- Gross Margin is written as a decimal number, for example 0.25 or 0.19386987300563566.
- Duplicate Order IDs: keep only the first row for each Order ID, in file order, and drop the rest.
- All other values are written unchanged.
- The file is comma-separated, UTF-8, with one header row and no index column.

Respond with only the complete code for lambda_function.py in a single Python code block, with no explanation before or after it.
