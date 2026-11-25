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

## Logging

Add one row to `log.csv` per model per prompt version. Result is `Pass` or `Fail`. Failed check is `Runs`, `Correct` or `Finishes`. Consistency reruns get their own rows, with the version written as `v2 run 2` and no code file.

## Data

The sales CSVs (10k, 100k and 1M rows) live in S3, not in this repo. The 1M-row file is over GitHub's 100 MB file limit. If you keep local copies, put them in `data/`, which git ignores.
