"""Send one prompt version to one model's API and save its response.

Usage:
  python reference/ask_model.py <function> <model> <version> [--run N] [--log] [--dry-run]

  function   transform, load or query
  model      claude, chatgpt or gemini (the model IDs are in models.json)
  version    the prompt version, e.g. v2: sends prompts/<F>_v2.md

  --run N    consistency rerun N (2 or 3) of a version that passed: asks again
             and saves to runs/<model>/asked/<F>_<version>_run<N>.json and .py
             (ignored by git) instead of chats/ and code/
  --log      if the response breaks the code-only rule, add the Fail row to log.csv
  --dry-run  print what would be sent, without calling the API

It sends the prompt file's text as the only message (no system prompt, no tools)
with the provider's default settings and models.json's max_output_tokens, then
saves:
  chats/<model>/<F>_<version>.json   the request, the full raw response, the
                                      model ID the API reported and token usage
  code/<model>/<F>_<version>.py      the code, only if the response passes the
                                      code-only rule

Code-only rule: the response must be exactly one fenced code block (```python,
```py or ```) with nothing before or after it. Anything else (an explanation,
two blocks, no block, a reply cut off at the token limit, a refusal) is a
Runs failure for that model and version, and no code file is written. On a
pass, upload the code and run run_check.py as usual.

Each version, and each rerun, is asked once. The script refuses to overwrite
an existing chat or code file, so a response can't be swapped for a better one.

API keys come from the environment or from .env in the repo root (copy
.env.example). Rate limits and server errors are retried by the SDK; an API
error that remains (bad key, no credit, daily limit) stops the script without
saving or logging anything, since it isn't the model's failure.
"""
import csv
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_check import FUNCTIONS, LOG_FILE, MODELS, REPO, Failed, csv_cell, log_row, recorded_name  # noqa: E402

MODELS_FILE = REPO / "models.json"
ENV_FILE = REPO / ".env"
TIMEOUT_SECONDS = 1200  # long enough for a slow reasoning response
RETRIES = 3

# One fenced block and nothing else around it. The body may not contain
# another fence line, so two blocks back to back don't count as one.
CODE_ONLY = re.compile(r"\A```(?:python|py)?[ \t]*\n(?P<code>.*?)\n?```\Z", re.DOTALL | re.IGNORECASE)
FENCE_LINE = re.compile(r"^[ \t]*```", re.MULTILINE)


# --- Settings -----------------------------------------------------------------

def load_models():
    return json.loads(MODELS_FILE.read_text(encoding="utf-8"))


def load_env():
    """Read KEY=value lines from .env into the environment (existing values win)."""
    if not ENV_FILE.exists():
        return
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        if value:
            os.environ.setdefault(key.strip(), value)


# --- Calling each API ---------------------------------------------------------
# Each returns (request, response_text, reported_model, stop_reason, usage, raw).
# request is what was sent, minus the key. raw is the SDK's full response as JSON.

def ask_anthropic(model, prompt, max_tokens, key):
    import anthropic
    client = anthropic.Anthropic(api_key=key, max_retries=RETRIES, timeout=TIMEOUT_SECONDS)
    request = {"model": model, "max_tokens": max_tokens,
               "messages": [{"role": "user", "content": prompt}]}
    # Streaming keeps a long response from hitting the request timeout.
    with client.messages.stream(**request) as stream:
        message = stream.get_final_message()
    text = "".join(block.text for block in message.content if block.type == "text")
    usage = {"input_tokens": message.usage.input_tokens, "output_tokens": message.usage.output_tokens}
    return request, text, message.model, message.stop_reason, usage, message.model_dump(mode="json")


def ask_openai(model, prompt, max_tokens, key):
    import openai
    client = openai.OpenAI(api_key=key, max_retries=RETRIES, timeout=TIMEOUT_SECONDS)
    request = {"model": model, "max_output_tokens": max_tokens, "input": prompt}
    response = client.responses.create(**request)
    stop = response.status
    if response.incomplete_details:
        stop = f"{stop}: {response.incomplete_details.reason}"
    usage = response.usage.model_dump(mode="json") if response.usage else None
    return request, response.output_text, response.model, stop, usage, response.model_dump(mode="json")


def ask_google(model, prompt, max_tokens, key):
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=key, http_options=types.HttpOptions(
        timeout=TIMEOUT_SECONDS * 1000,  # milliseconds
        retry_options=types.HttpRetryOptions(attempts=RETRIES + 1)))
    request = {"model": model, "contents": prompt, "config": {"max_output_tokens": max_tokens}}
    response = client.models.generate_content(
        model=model, contents=prompt,
        config=types.GenerateContentConfig(max_output_tokens=max_tokens))
    candidate = response.candidates[0] if response.candidates else None
    stop = str(candidate.finish_reason.value) if candidate and candidate.finish_reason else None
    if candidate is None and response.prompt_feedback:
        stop = f"blocked: {response.prompt_feedback.block_reason}"
    usage = response.usage_metadata.model_dump(mode="json", exclude_none=True) if response.usage_metadata else None
    return request, response.text or "", response.model_version, stop, usage, response.model_dump(mode="json", exclude_none=True)


ASK = {"anthropic": ask_anthropic, "openai": ask_openai, "google": ask_google}
CUT_OFF = {"max_tokens", "incomplete: max_output_tokens", "MAX_TOKENS"}


# --- Checking the response ----------------------------------------------------

def extract_code(text, stop_reason):
    """Return (code, None) if the response is exactly one code block, else (None, reason)."""
    if stop_reason in CUT_OFF:
        return None, f"response cut off at the output token limit ({stop_reason})"
    stripped = text.strip()
    if not stripped:
        return None, f"empty response (stop reason: {stop_reason})"
    fences = len(FENCE_LINE.findall(stripped))
    if fences == 0:
        return None, "no code block in the response"
    if fences == 1:
        return None, "the code block is never closed"
    if fences > 2:
        return None, "more than one code block in the response"
    match = CODE_ONLY.match(stripped)
    if not match:
        if not stripped.startswith("```"):
            return None, "text before the code block"
        return None, "text after the code block"
    return match.group("code") + "\n", None


# --- Main ---------------------------------------------------------------------

def parse_args(argv):
    argv = list(argv)
    run = None
    if "--run" in argv:
        i = argv.index("--run")
        if i + 1 >= len(argv) or not argv[i + 1].isdigit() or int(argv[i + 1]) < 2:
            sys.exit("--run needs a rerun number: 2 or 3")
        run = int(argv[i + 1])
        del argv[i:i + 2]
    flags = {a for a in argv if a.startswith("--")}
    unknown = flags - {"--log", "--dry-run"}
    if unknown:
        sys.exit(f"Unknown option {', '.join(sorted(unknown))}\n\n{__doc__}")
    positional = [a for a in argv if not a.startswith("--")]
    if len(positional) != 3 or positional[0] not in FUNCTIONS or positional[1] not in MODELS:
        sys.exit(__doc__)
    function, model, version = positional
    if not re.fullmatch(r"v\d+", version):
        sys.exit("Version should look like v1, v2, ...")
    return function, model, version, run, "--log" in flags, "--dry-run" in flags


def main(argv):
    function, model, version, run, log, dry_run = parse_args(argv)
    letter = FUNCTIONS[function]
    prompt_path = REPO / "prompts" / f"{letter}_{version}.md"
    if not prompt_path.exists():
        sys.exit(f"Missing {prompt_path.relative_to(REPO)}")
    if run:
        # Consistency reruns aren't committed: they go under runs/ (ignored by git).
        if not (REPO / "code" / model / f"{letter}_{version}.py").exists():
            sys.exit(f"No code/{model}/{letter}_{version}.py: reruns are only for a version that passed")
        asked = REPO / "runs" / model / "asked"
        chat_path = asked / f"{letter}_{version}_run{run}.json"
        code_path = asked / f"{letter}_{version}_run{run}.py"
        version_label = f"{version} run {run}"
    else:
        chat_path = REPO / "chats" / model / f"{letter}_{version}.json"
        code_path = REPO / "code" / model / f"{letter}_{version}.py"
        version_label = version
    for path in (chat_path, code_path):
        if path.exists():
            sys.exit(f"{path.relative_to(REPO)} already exists: each version (and each rerun) is asked once.\n"
                     f"Write the next prompt version instead.")

    models = load_models()
    settings = models[model]
    provider, model_id = settings["provider"], settings["model"]
    max_tokens = models["max_output_tokens"]
    # Send LF line endings whatever git checked out (Windows checkouts can have
    # CRLF), so every teammate sends the model exactly the same text.
    with open(prompt_path, encoding="utf-8", newline="") as f:
        prompt = f.read().replace("\r\n", "\n")

    print(f"{letter} {version_label} to {model} ({provider} {model_id}), "
          f"prompt {len(prompt)} characters, max_output_tokens {max_tokens}")
    if dry_run:
        print("dry run: nothing sent")
        return 0

    load_env()
    key = os.environ.get(settings["key_env"])
    if not key:
        sys.exit(f"No {settings['key_env']}: put it in .env (copy .env.example) or set it in your shell")

    asked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    print("  waiting for the response...", flush=True)
    try:
        request, text, reported, stop, usage, raw = ASK[provider](model_id, prompt, max_tokens, key)
    except Exception as e:  # API errors are setup problems, not model failures
        sys.exit(f"API error from {provider}: {type(e).__name__}: {e}\n"
                 f"Nothing was saved or logged. Fix the problem and run again.")

    code, problem = extract_code(text, stop)
    chat = {
        "function": letter, "version": version_label, "model": model, "provider": provider,
        "requested_model": model_id, "reported_model": reported, "asked_at": asked_at,
        "prompt_file": prompt_path.relative_to(REPO).as_posix(),
        "request": request, "stop_reason": stop, "usage": usage,
        "code_only": "pass" if code else f"fail: {problem}",
        "response_text": text, "raw_response": raw,
    }
    chat_path.parent.mkdir(parents=True, exist_ok=True)
    chat_path.write_text(json.dumps(chat, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"  reported model {reported}, stop reason {stop}, usage {json.dumps(usage)}")
    print(f"  saved {chat_path.relative_to(REPO)}")

    if code:
        code_path.parent.mkdir(parents=True, exist_ok=True)
        with open(code_path, "w", encoding="utf-8", newline="") as f:
            f.write(code)
        print(f"  saved {code_path.relative_to(REPO)} ({code.count(chr(10))} lines)")
        run_option = f" --run {run}" if run else ""
        print(f"\nCode-only rule: PASS. Upload the code, then run:\n"
              f"  python reference/run_check.py {function} {model} {version}{run_option} --log")
        return 0

    failure = Failed("Runs", f"broke the code-only rule: {problem}")
    row = log_row(function, model, version_label, "", recorded_name(model, letter, version), failure)
    print(f"\nFAIL: Runs ({failure.detail})")
    print("log row: " + ",".join(csv_cell(c) for c in row))
    if log:
        with open(LOG_FILE, "a", newline="", encoding="utf-8") as f:
            csv.writer(f, lineterminator="\n").writerow(row)
        print(f"added to {LOG_FILE.name}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
