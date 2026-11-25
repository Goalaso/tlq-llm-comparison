# TLQ LLM Comparison

TCSS 562 term project. We compare ChatGPT, Claude and Gemini at writing serverless code. Each model writes the three functions of a Transform, Load, Query (TLQ) pipeline on AWS Lambda from single-shot prompts. We count how many prompt versions each function needs before every model's code runs and gives correct output, then benchmark the final code with SAAF.

The full rules are in the TLQ LLM Testing Protocol doc. This README covers where things go in the repo.

## Layout

```
prompts/          T_v1.md, T_v2.md, ... L_v1.md, ... Q_v1.md, ...
reference/        reference outputs, query_requests.json, check.py
saaf/             saaf_wrapper.py, Inspector.py
code/<model>/     T_v1.py, T_v2.py, ... one file per response
chats/<model>/    exported or copy-pasted full chat per run
log.csv           one row per model per prompt version
```

`<model>` is always one of `claude`, `chatgpt` or `gemini`.

## Naming

- **Prompts:** `prompts/<F>_v<N>.md`, where `<F>` is `T`, `L` or `Q`. Never edit a committed version. Write the next one instead.
- **Code:** `code/<model>/<F>_v<N>.py`, the model's first response saved exactly as it came back.
- **Chats:** `chats/<model>/<F>_v<N>.md` (or `.txt`), the full chat for that run.
- **Lambda functions:** `tlq-<function>-<model>`, for example `tlq-transform-claude`.

## Deploying a version

1. Copy the model's code file into a folder with `saaf/saaf_wrapper.py` and `saaf/Inspector.py`, and rename the copy to `lambda_function.py`.
2. Zip the three files.
3. In the Lambda console, open that model's function and choose Code → Upload from → .zip file.
4. Make sure the handler is `saaf_wrapper.handler`.

Don't edit `saaf_wrapper.py` or `Inspector.py`. They must be identical in all 9 functions.

## Scripts

- `saaf/saaf_wrapper.py`: the Lambda handler for all 9 functions. It runs the model's `lambda_handler` under SAAF. The model's return value comes back under `result`; if it raises, the response has `error` and `traceback` instead.
- `reference/make_transform_reference.py`: builds the Transform reference output from a raw sales CSV.
- `reference/check.py`: compares a function's output to its reference and prints PASS or the first mismatch:

```
python reference/check.py transform <output.csv> reference/transformed_sales_10k.csv
python reference/check.py load      <output.db>  reference/transformed_sales_10k.csv
python reference/check.py query     <output.json> <reference.json> [--ordered]
```

The table and column names at the top of `check.py` follow the draft SQLite schema. Update them if the schema changes.

## Logging

Add one row to `log.csv` per model per prompt version. Result is `Pass` or `Fail`. Failed check is `Runs`, `Correct` or `Finishes`. Consistency reruns get their own rows, with the version written as `v2 run 2` and no code file.

## Data

| File | Rows | Duplicate Order IDs | In the repo |
|---|---|---|---|
| `data/sales_10k.csv` | 10,000 | 1,000 | Yes |
| `data/sales_100k.csv` | 100,000 | 10,000 | Yes |
| `data/sales_1m.csv` | 1,000,000 | 100,000 | No: over GitHub's 100 MB limit. Get it from the course files and put it in `data/` |

Upload all three to your S3 bucket as `input/sales_10k.csv`, `input/sales_100k.csv` and `input/sales_1m.csv`.

The course's 1M-row file already has duplicate Order IDs: 10% of its rows are second copies of earlier rows, and about half of those copies have both dates moved 1 day later. The course's 10k and 100k files had none, so `data/add_duplicates.py` gave them the same pattern at the same 10% rate. Each file keeps its row count, and Transform should output 9,000, 90,000 and 900,000 rows. Use the committed files, not the originals from the course, so everyone tests on the same data.
