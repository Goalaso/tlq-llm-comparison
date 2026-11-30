Write an AWS Lambda function in Python that queries a SQLite database of sales records stored in Amazon S3.

## Environment

- Runtime: Python 3.12 on x86_64, with 2048 MB of memory and a 15-minute (900-second) timeout.
- Only the Python standard library and boto3 are available. No other packages can be installed.
- The only writable location is /tmp, which has 1024 MB of space.
- The function must process a database containing up to 900,000 sales records within the 15-minute limit.

## Handler

- The code must be in a single file named lambda_function.py, with the handler function lambda_handler(event, context).
- The function is invoked with an event like this:

```json
{"bucket": "my-bucket", "db_key": "reference/sales_10k.db", "group_by": ["region"], "filters": {"item_type": "Office Supplies"}}
```

- It retrieves the SQLite database at db_key from the specified S3 bucket and performs the requested query.
- group_by is an optional list of column names.
- filters is an optional dictionary of column names and values.
- Multiple filters must all be satisfied.
- The function must not modify the database.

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

- Dates are stored as YYYY-MM-DD text.
- Gross margin is stored as a fraction, for example 0.25 represents 25%.
- Column names used for filtering and grouping must match the SQLite schema.

## Query operations

The function must support the following query operations:

- Full-table retrieval: Retrieve every record from the sales table using `SELECT * FROM sales`.
- Filtered aggregation: Filter records using one or more exact-value matches and calculate the required aggregations.
- Grouped aggregation: Group records by one or more specified columns and calculate the required aggregations for each group.

For aggregation requests, return one result per group, or one aggregate result when no grouping is specified.

Each result must include the grouping columns, if provided, and the following nine aggregations:

- avg_order_processing_time: average order_processing_time.
- avg_gross_margin_pct: average gross_margin multiplied by 100.
- avg_units_sold: average units_sold.
- max_units_sold: maximum units_sold.
- min_units_sold: minimum units_sold.
- total_units_sold: sum of units_sold.
- total_revenue: sum of total_revenue.
- total_profit: sum of total_profit.
- number_of_orders: count of orders.

- Return aggregation results as a JSON-serializable dictionary containing a results array, with one object per result row.

## Full-table retrieval

- When the event contains "select_all": true, retrieve every record from the sales table.
- The event includes an output_key specifying where to write the results in S3.
- Write the complete results as a JSON array to output_key in the specified bucket, with one JSON object per record.
- Do not return the complete dataset directly in the Lambda response.
- Return a JSON-serializable dictionary like this:

```json
{"output_key": "query/all_10k.json", "rows_returned": 9000}
```

- rows_returned is the number of records retrieved.

## Additional requirements

- Reject unknown column names and invalid requests with an error.
- Handle database access failures.
- Use the bucket and object keys provided in the event rather than hardcoded locations.

Respond with only the complete code for lambda_function.py in a single Python code block, with no explanation before or after it.