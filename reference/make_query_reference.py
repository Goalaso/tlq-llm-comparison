import csv
import json
import sqlite3
import sys
from pathlib import Path

import check

reference_dir = Path(__file__).resolve().parent

size = sys.argv[1].lower() if len(sys.argv) > 1 else "10k"
if size not in ("10k", "100k", "1m"):
    sys.exit("Usage: python reference/make_query_reference.py [10k|100k|1m]")

db_path = reference_dir / f"sales_{size}.db"
csv_path = reference_dir / f"transformed_sales_{size}.csv"
requests_path = reference_dir / "query_requests.json"
output_dir = reference_dir / "query"

# SQLite schema: (column name, CSV header, data type)
columns = [
    ("region", "Region", "TEXT"),
    ("country", "Country", "TEXT"),
    ("item_type", "Item Type", "TEXT"),
    ("sales_channel", "Sales Channel", "TEXT"),
    ("order_priority", "Order Priority", "TEXT"),
    ("order_date", "Order Date", "TEXT"),
    ("order_id", "Order ID", "INTEGER PRIMARY KEY"),
    ("ship_date", "Ship Date", "TEXT"),
    ("units_sold", "Units Sold", "INTEGER"),
    ("unit_price", "Unit Price", "REAL"),
    ("unit_cost", "Unit Cost", "REAL"),
    ("total_revenue", "Total Revenue", "REAL"),
    ("total_cost", "Total Cost", "REAL"),
    ("total_profit", "Total Profit", "REAL"),
    ("order_processing_time", "Order Processing Time", "INTEGER"),
    ("gross_margin", "Gross Margin", "REAL"),
]

# Create the reference database only if missing.
if db_path.exists():
    print("Reference SQLite database found. Reusing existing database.")
else:
    print("Reference database missing. Creating from transformed CSV.")

    with open(csv_path, newline="", encoding="utf-8-sig") as file:
        records = list(csv.DictReader(file))

    connection = sqlite3.connect(db_path)

    try:
        definitions = ", ".join(
            f'"{name}" {data_type}' for name, _, data_type in columns
        )
        connection.execute(f"CREATE TABLE sales ({definitions})")

        values = []
        for record in records:
            row = []
            for name, header, data_type in columns:
                value = record[header]
                if data_type.startswith("INTEGER"):
                    value = int(value)
                elif data_type == "REAL":
                    value = float(value)
                row.append(value)
            values.append(row)

        placeholders = ", ".join("?" for _ in columns)
        connection.executemany(
            f"INSERT INTO sales VALUES ({placeholders})", values
        )
        connection.commit()
    finally:
        connection.close()

    print(f"Created {db_path.name} with {len(records)} records.")

# Verify the existing or newly created database.
connection = sqlite3.connect(db_path)
connection.row_factory = sqlite3.Row

try:
    actual_schema = connection.execute(
        'PRAGMA table_info("sales")'
    ).fetchall()

    expected_names = [name for name, _, _ in columns]
    actual_names = [row["name"] for row in actual_schema]

    if actual_names != expected_names:
        raise ValueError("Reference database schema does not match protocol.")

    if not any(
        row["name"] == "order_id" and row["pk"] == 1
        for row in actual_schema
    ):
        raise ValueError("order_id is not the primary key.")

    check.check_load(str(db_path), str(csv_path))
    print("Reference database validation passed.")

    # Generate expected Query results.
    output_dir.mkdir(exist_ok=True)

    with open(requests_path, encoding="utf-8") as file:
        requests = json.load(file)

    valid_columns = set(expected_names)

    for test in requests:
        name = test["name"]
        request = test["request"]

        if request.get("select_all"):
            sql = 'SELECT * FROM "sales"'
            parameters = []
        else:
            filters = request.get("filters", {})
            group_by = request.get("group_by", [])

            if not set(filters).issubset(valid_columns):
                raise ValueError(f"Unknown filter column in {name}")

            if not set(group_by).issubset(valid_columns):
                raise ValueError(f"Unknown grouping column in {name}")

            selected = [f'"{column}"' for column in group_by]

            selected += [
                'AVG(order_processing_time) AS avg_order_processing_time',
                'AVG(gross_margin) * 100 AS avg_gross_margin_pct',
                'AVG(units_sold) AS avg_units_sold',
                'MAX(units_sold) AS max_units_sold',
                'MIN(units_sold) AS min_units_sold',
                'SUM(units_sold) AS total_units_sold',
                'SUM(total_revenue) AS total_revenue',
                'SUM(total_profit) AS total_profit',
                'COUNT(*) AS number_of_orders',
            ]

            sql = "SELECT " + ", ".join(selected) + ' FROM "sales"'
            parameters = list(filters.values())

            if filters:
                conditions = [
                    f'"{column}" = ?' for column in filters
                ]
                sql += " WHERE " + " AND ".join(conditions)

            if group_by:
                sql += " GROUP BY " + ", ".join(
                    f'"{column}"' for column in group_by
                )

        results = [
            dict(row) for row in connection.execute(sql, parameters)
        ]

        output_path = output_dir / f"{name}_{size}.json"

        with open(output_path, "w", encoding="utf-8") as file:
            json.dump(results, file, indent=2)

        print(f"{name}: {len(results)} result rows -> {output_path.name}")

finally:
    connection.close()

print("Query reference generation complete.")