# TLQ LLM Comparison

TCSS 562 term project. We compare ChatGPT, Claude and Gemini at writing serverless code. Each model writes the three functions of a Transform, Load, Query (TLQ) pipeline on AWS Lambda from single-shot prompts. We count how many prompt versions each function needs before every model's code runs and gives correct output, then benchmark the final code with SAAF.

The rules, in short:

- Every prompt version goes to all three models, through the API, with no system prompt, tools or conversation history. Only the first response is kept.
- Each function is checked on the 10,000-row reference input: it **Runs** without error, its output is **Correct** against the reference, and it **Finishes** the 1,000,000-row input within Lambda's 900-second limit.
- If any model fails a check, the prompt may be revised to clarify or add requirements, but never to name an algorithm or implementation. The new version is sent to all three models again.
- Once a version passes for all three models, each model gets two more independent generations from it to measure consistency.
- Phase 2 benchmarks the accepted functions under warm, scaling, concurrency and cold-start runs (`experiments.py`).

The final report describes the method and results in full. This README covers where things are in the repo and how to rerun each step.

## Results at a glance

- **Final prompts:** Transform `T_v2`, Load `L_v1`, Query `Q_v1`. Transform needed one revision: ChatGPT's `T_v1` code wrote Gross Margin as a fraction (`12625/65121`), so `T_v2` adds one line saying it is a decimal. Every other function passed on its first prompt.
- **Consistency:** all 27 generations from the final prompts (3 models × 3 functions × 3 runs) passed every check. See `log_T.csv`, `log_L.csv` and `log_Q.csv`.
- **Stricter checks:** the final Load and Query functions passed all 24, in `strict_results.csv`.
- **Performance:** raw results are in `results/`, and the tables, figures and a plain-text summary are in `analysis/` (see `analysis/README.md`).

## Rerunning the performance experiments

Each step is explained in the sections below.

1. **AWS:** create the bucket, the role and the nine functions ("AWS setup").
2. **Your computer:** install the requirements, sign in with `aws login`, fill in `run_settings.json`, get the 1M dataset, build the reference files, and run `run_check.py setup` ("One-time setup" under "Running and checking a version").
3. **Deploy** the final code (`T_v2`, `L_v1`, `Q_v1`) to the nine functions ("Deploying a version"). Optionally, check each one with `run_check.py`.
4. **Run** `experiments.py`, after moving our `results/` aside ("Performance experiments").
5. **Analyze** with `analysis/analyze.py`.

You don't need API keys for this; they are only for generating code with `ask_model.py`. The models' code is already in `code/`. Asking the models again would give different code, and model versions may have been retired.

## Layout

```
prompts/          T_v1.md, T_v2.md, L_v1.md, Q_v1.md: every prompt version sent to the models
code/<model>/     the code from each model's response, one file per prompt version
chats/<model>/    the request and full API response for each prompt version
models.json       the API model ID for each <model>
log_T.csv         Phase 1 results, one row per model per prompt version (log_L.csv, log_Q.csv likewise)
strict_results.csv  stricter checks of the final Load and Query functions (strict_check.py)
reference/        reference outputs and the scripts: ask_model.py, run_check.py, check.py,
                  strict_check.py, experiments.py, make_transform_reference.py, make_query_reference.py
saaf/             saaf_wrapper.py and Inspector.py (the SAAF wrapper deployed with every function),
                  test_lambda_function.py (a setup test)
aws/              tlq-s3-access.json (S3 policy for the Lambda role)
data/             the 10k and 100k input datasets, and add_duplicates.py
results/          Phase 2 performance results, one CSV per experiment (experiments.py)
analysis/         analyze.py and the tables, figures and summary it makes from results/
requirements.txt  Python packages for the scripts in reference/
.env.example, run_settings.example.json   templates for your API keys and bucket name
```

`<model>` is always one of `claude`, `chatgpt` or `gemini`. They map to these API models (in `models.json`), all with the provider's default settings:

| `<model>` | API model | Key from |
|---|---|---|
| `claude` | `claude-sonnet-5-5` | Anthropic Console |
| `chatgpt` | `gpt-6.2-sol` | OpenAI Platform |
| `gemini` | `gemini-4-hydrogen` | Google AI Studio |

## Naming

- **Prompts:** `prompts/<F>_v<N>.md`, where `<F>` is `T`, `L` or `Q`. Never edit a version once it has been sent to a model. Write the next one instead. Every prompt ends with the same line: "Respond with only the complete code for lambda_function.py in a single Python code block, with no explanation before or after it."
- **Code:** `code/<model>/<F>_v<N>.py`, the code block from the model's response, written by `ask_model.py`.
- **Chats:** `chats/<model>/<F>_v<N>.json`, the request, the raw API response, the model ID the API reported and the token usage, written by `ask_model.py`.
- **Lambda functions:** `tlq-<function>-<model>`, for example `tlq-transform-claude`.

## AWS setup (in your own account)

Use the same region for everything. We used us-east-2. In Phase 1 each team member tested their function in their own account; Phase 2 ran all nine functions from one account. To reproduce everything, set up all nine in one account.

1. **Bucket:** create `tlq-team6-<your-suffix>` with the default settings (public access blocked, versioning off).
2. **Role:** in IAM, create a role for the Lambda service named `tlq-team6-lambda-role` with the `AWSLambdaBasicExecutionRole` managed policy. Then open the role, choose Add permissions → Create inline policy → JSON, paste `aws/tlq-s3-access.json` with your bucket name in both places, and name it `tlq-s3-access`. On an AWS Academy Learner Lab, use the existing LabRole instead.
3. **Functions:** create the nine functions `tlq-transform-<model>`, `tlq-load-<model>` and `tlq-query-<model>`, where `<model>` is `claude`, `chatgpt` and `gemini`. Author from scratch, Python 3.12, x86_64, the existing role above. Then set Configuration → General configuration to 2048 MB memory, 1024 MB ephemeral storage and a 15 min timeout, and Code → Runtime settings → Handler to `saaf_wrapper.handler`. Deploy code to them as described under "Deploying a version".
4. **Your own permissions:** the scripts run on your computer as your AWS identity, which needs to invoke the nine functions and read, write and list the bucket. An administrator user or role has both.
5. **Concurrency quota:** the concurrency experiment runs 10 copies of a function at once, and the cold-start experiment calls all 9 functions at once. Some new accounts start with a Lambda concurrency quota of only 10. Check "Concurrent executions" in Service Quotas, and request an increase if it is that low.

## Asking a model

```
python reference/ask_model.py transform claude v1 --log
```

This sends `prompts/T_v1.md` as the only message, with no system prompt, no tools and the provider's default settings, and saves the chat and code files above. Each version is asked once per model: the script won't overwrite an existing chat or code file.

If the response is anything other than a single code block (an explanation, two blocks, no block, or a reply cut off at the token limit), that's a Runs failure for that version. No code file is written, and `--log` adds the Fail row. API errors (bad key, no credit, Gemini's 20-requests-a-day limit) stop the script without saving or logging anything, so run it again once they're fixed. Add `--dry-run` to check the prompt and model without sending anything.

Consistency reruns of a version that passed ask the model again: `python reference/ask_model.py transform claude v2 --run 2 --log`. They aren't committed. The response and code go to `runs/<model>/asked/T_v2_run2.json` and `.py`, which git ignores. Upload that code and check it with `run_check.py ... --run 2 --log`.

API keys:

1. Copy `.env.example` to `.env` (git ignores it) and paste in your keys. Never commit a key.
2. **Claude and ChatGPT:** create a key on the API keys page of the Anthropic Console and the OpenAI Platform. Both need prepaid API credit.
3. **Gemini:** in Google AI Studio, create a new project and a key in it. The free tier allows 20 requests a day per project. Google may use free-tier prompts for training, which is fine for these prompts but not for anything private.

## Deploying a version

1. Copy the model's code file into a folder with `saaf/saaf_wrapper.py` and `saaf/Inspector.py`, and rename the copy to `lambda_function.py`.
2. Zip the three files.
3. In the Lambda console, open that model's function and choose Code → Upload from → .zip file.
4. Make sure the handler is `saaf_wrapper.handler`.

Don't edit `saaf_wrapper.py` or `Inspector.py`. They must be identical in all 9 functions.

## Running and checking a version

After uploading a model's code, `reference/run_check.py` runs all three checks and writes the log row:

```
python reference/run_check.py transform claude v2 --log
python reference/run_check.py load gemini v1 --log
python reference/run_check.py transform gemini v2 --run 2 --log    (consistency rerun)
```

It invokes `tlq-<function>-<model>` on the 10k file, downloads the output from S3, runs `check.py`, and then runs the 1M file to check that it finishes. It stops at the first failed check (Runs, Correct or Finishes) and prints the log row; `--log` also adds the row to the function's log (`log_T.csv`, `log_L.csv` or `log_Q.csv`). Everything it downloads goes in `runs/`, which git ignores. The log's model column is the model ID the API reported, taken from the chat file.

One-time setup:

1. `pip install -r requirements.txt`
2. `aws login` to sign in to your own AWS account (needs AWS CLI 2.32 or later; add `--remote` if the browser doesn't open). Sessions last up to 12 hours, so sign in again when commands report an expired session.
3. Copy `run_settings.example.json` to `run_settings.json` (git ignores it) and put in your bucket name. Change `region` if you didn't use us-east-2, and set `profile` if you signed in with `aws login --profile <name>`.
4. Put `data/sales_1m.csv` in place (see "Data" below) and build any reference files you don't have (see the commands below this list). Then `python reference/run_check.py setup` uploads the data files and reference files to your bucket.
5. Test your setup before any model code: zip `saaf/saaf_wrapper.py`, `saaf/Inspector.py`, `reference/make_transform_reference.py` and `saaf/test_lambda_function.py` (renamed to `lambda_function.py`), upload it to one of your functions, and run `python reference/run_check.py transform <model> v0 --sizes 10k`. A PASS means the wrapper, your role's S3 access and the scripts all work. The test runs as a Transform, so if you are only setting up Load or Query functions, create a temporary `tlq-transform-claude` function with the same settings for it, and delete it afterwards. If you see `Missing Dependency ... botocore[crt]`, rerun step 1.

If you created your role before `s3:AbortMultipartUpload` was added to `aws/tlq-s3-access.json`, update your inline policy to match. Without it, model code that uploads large files in parts can hit an access error when it cleans up after a failure.

Reference files beyond the 10k CSV are too big for GitHub. The submitted zip includes the ones we used for 10k and 100k (`reference/sales_10k.db`, `reference/sales_100k.db`, `reference/transformed_sales_100k.csv`). The 1M ones are too big even for the zip. Build any missing file with the commands below, then run setup again:

```
python reference/make_transform_reference.py data/sales_100k.csv reference/transformed_sales_100k.csv
python reference/make_transform_reference.py data/sales_1m.csv reference/transformed_sales_1m.csv
python reference/make_query_reference.py 10k      (builds reference/sales_10k.db)
python reference/make_query_reference.py 100k     (builds reference/sales_100k.db)
```

Load's 1M run in `run_check.py` needs `transformed_sales_1m.csv`, and the cold-start experiment needs the two 100k files.

The event payloads sent to each function are in the "Event payloads" section at the top of `run_check.py`.

## Stricter checks (for the report)

The standard Load check compares only the row count, revenue total, Order IDs and primary key, and its three Query requests don't test rejecting bad columns. `reference/strict_check.py` adds stricter checks on the final functions. Its results are reported separately and never change the logs:

```
python reference/strict_check.py load all v1 --log
python reference/strict_check.py query all v1 --log
```

- **load:** every value of every row in each model's database must match `reference/sales_10k.db`, along with the column names, declared types, primary key, the type each value is stored as, and `rows_loaded`.
- **query:** the requests in `reference/query_strict_requests.json`: grouping by two columns, a filter with a grouping, a filter on a number, and three requests that must be rejected (an unknown group_by column, an unknown filter column, and a column name carrying SQL). A request counts as rejected if the handler raises or returns an error (an `error` key or a `statusCode` of 400 or more). Crashing outside the handler doesn't count.

It needs the reference database `reference/sales_10k.db` (in the submitted zip, or built as described under "Running and checking a version"), uploaded with `run_check.py setup`. `--log` adds the results to `strict_results.csv`, and the responses are saved in `runs/<model>/strict/`.

## Performance experiments (Phase 2)

`reference/experiments.py` benchmarks the 9 final functions from one machine. Deploy the final code to all nine first: `code/<model>/T_v2.py` to `tlq-transform-<model>`, `L_v1.py` to `tlq-load-<model>` and `Q_v1.py` to `tlq-query-<model>`.

**Before rerunning, move our results out of the way.** The script resumes from whatever is in `results/`, and our complete results are committed there, so it would find nothing left to do. Rename `results/` to something like `results_original/` first; the script then creates a fresh `results/`.

```
python reference/experiments.py all --dry-run     (the plan and a time estimate)
python reference/experiments.py all
python reference/experiments.py warm scaling      (only some experiments)
```

A pipeline is Transform on `input/sales_<size>.csv`, Load on that model's own Transform output, then Query on that model's own database, grouped by region. If a step fails, the rest of that pipeline is skipped and the failure is recorded. Each round runs the three models one after another, in a different order each round, so they share the same time window.

| Experiment | What one round does | Rounds |
|---|---|---|
| `warm` | one 100k pipeline per model | 100 |
| `scaling` | one 10k and one 1M pipeline per model | 10 |
| `concurrency` | 1, 5 and 10 pipelines per model started at the same moment | 5 |
| `cold` | waits 5 or 10 minutes, then calls all 9 functions at once on the 100k reference inputs | 5 of each |

Each experiment starts with an unrecorded warm-up pipeline per model. The round counts, sizes, idle times and Query request are settings at the top of the script; `--rounds N` overrides the count for a quick trial. Everything takes about 2 hours, most of it the cold-start waits. Our full run was 1,890 recorded calls and about $0.09 of Lambda compute, before the free tier, plus small S3 request charges.

Each call becomes one row in `results/<experiment>.csv`: the model, function, size, concurrency, the idle time before the call, the client's turnaround time, the SAAF metrics (`runtime_ms` is the main one, plus `newcontainer`, the CPU deltas and memory), and Lambda's own timings from the log tail (`init_ms` is the cold-start setup time, 0 on a warm container; `duration_ms`, `billed_ms`, `max_memory_mb`). A round's rows are saved as soon as it finishes, so if the run stops (expired `aws login`, sleep, Ctrl+C), run the same command again and it skips the rounds already saved. Sign in right before a long run, since sessions last up to 12 hours, and keep the computer from sleeping. Other programs on the computer don't change `runtime_ms` or `init_ms`, which Lambda measures; they can only add to the client time.

It needs the same setup as `run_check.py`. Outputs go to `<model>/exp/` in the bucket and are overwritten each round.

To turn the results into the report's tables and figures, run `python analysis/analyze.py` after `pip install pandas scipy matplotlib`. See `analysis/README.md`.

## Scripts

- `saaf/saaf_wrapper.py`: the Lambda handler for all 9 functions. It runs the model's `lambda_handler` under SAAF. The model's return value comes back under `result`; if it raises, the response has `error` and `traceback` instead.
- `reference/ask_model.py`: sends a prompt version to a model's API and saves the response (above).
- `reference/make_query_reference.py`: builds the Query reference outputs in `reference/query/` from `query_requests.json` and the reference database.
- `reference/make_transform_reference.py`: builds the Transform reference output from a raw sales CSV.
- `reference/run_check.py`: runs a deployed function and checks it (above).
- `reference/experiments.py`: runs the Phase 2 performance experiments (above).
- `reference/check.py`: compares a function's output to its reference and prints PASS or the first mismatch. `run_check.py` calls it for you; run it by hand only on a file you downloaded yourself:

```
python reference/check.py transform <output.csv> reference/transformed_sales_10k.csv
python reference/check.py load      <output.db>  reference/transformed_sales_10k.csv
python reference/check.py query     <output.json> <reference.json> [--ordered]
```

The SQLite table and column names the checks expect are listed at the top of `check.py`.

## Logging

Each function has its own log, since each function was tested by a different team member: `log_T.csv`, `log_L.csv` and `log_Q.csv`. Add one row per model per prompt version (`--log` does this for you). Result is `Pass` or `Fail`. Failed check is `Runs`, `Correct` or `Finishes`. Consistency reruns get their own rows, with the version written as `v2 run 2` and no code file.

## Data

| File | Rows | Duplicate Order IDs | In the repo |
|---|---|---|---|
| `data/sales_10k.csv` | 10,000 | 1,000 | Yes |
| `data/sales_100k.csv` | 100,000 | 10,000 | Yes |
| `data/sales_1m.csv` | 1,000,000 | 100,000 | Not on GitHub (over its 100 MB file limit), but included in the submitted zip. It is the unchanged course file |

Upload all three to your S3 bucket as `input/sales_10k.csv`, `input/sales_100k.csv` and `input/sales_1m.csv`.

The course's 1M-row file already has duplicate Order IDs: 10% of its rows are second copies of earlier rows, and about half of those copies have both dates moved 1 day later. The course's 10k and 100k files had none, so `data/add_duplicates.py` gave them the same pattern at the same 10% rate. Each file keeps its row count, and Transform should output 9,000, 90,000 and 900,000 rows. Use the committed files, not the originals from the course, so everyone tests on the same data.
