Write an AWS Lambda function in Python that loads a CSV file of sales records stored in Amazon S3 into a SQLite database.

## Environment

- Runtime: Python 3.12 on x86_64, with 2048 MB of memory and a 15-minute (900-second) timeout.
- Only the Python standard library and boto3 are available. No other packages can be installed.
- The only writable location is /tmp, which has 1024 MB of space.
- The function must process an input file of 900,000 rows (about 140 MB) within the 15-minute limit.

## Handler

- The code must be in a single file named lambda_function.py, with the handler function lambda_handler(event, context).
- The function is invoked with an event like this:

```json
{"bucket": "my-bucket", "input_key": "transformed/sales_10k.csv", "db_key": "db/sales_10k.db"}
```

- It reads the CSV file at input_key in the bucket, loads it into a new SQLite database, and writes the database file to db_key in the same bucket.
- It returns a JSON-serializable dictionary:

```json
{"db_key": "db/sales_10k.db", "rows_loaded": 9000}
```

  rows_loaded is the number of rows in the sales table after loading.

## Input file

The input is a comma-separated, UTF-8 file with one header row. The columns, in order, are:

Region, Country, Item Type, Sales Channel, Order Priority, Order Date, Order ID, Ship Date, Units Sold, Unit Price, Unit Cost, Total Revenue, Total Cost, Total Profit, Order Processing Time, Gross Margin

- Order Date and Ship Date are dates in YYYY-MM-DD format, for example 2013-06-17.
- Order Priority is one of the words Low, Medium, High or Critical.
- Order ID is an integer. Each Order ID appears on only one row.
- Units Sold and Order Processing Time are integers. Unit Price, Unit Cost, Total Revenue, Total Cost, Total Profit and Gross Margin are decimal numbers.

## Database

The SQLite database contains one table named sales with the following columns and types:

- region: TEXT
- country: TEXT
- item_type: TEXT
- sales_channel: TEXT
- order_priority: TEXT
- order_date: TEXT
- order_id: INTEGER PRIMARY KEY
- ship_date: TEXT
- units_sold: INTEGER
- unit_price: REAL
- unit_cost: REAL
- total_revenue: REAL
- total_cost: REAL
- total_profit: REAL
- order_processing_time: INTEGER
- gross_margin: REAL

- Each column holds the values from the input column with the same name, written in lowercase with spaces replaced by underscores. For example, Item Type goes in item_type.
- Every data row of the input file becomes one row in the sales table.
- Values are stored with the types above. Dates are stored as YYYY-MM-DD text, unchanged from the input.
- Each run creates a new database. If a file already exists at db_key, it is replaced.

## Additional requirements

- Use the bucket and object keys provided in the event rather than hardcoded locations.

Respond with only the complete code for lambda_function.py in a single Python code block, with no explanation before or after it.