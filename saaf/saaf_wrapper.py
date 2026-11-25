"""SAAF wrapper shared by all 9 TLQ Lambda functions.

Deploy this file unchanged next to Inspector.py and the model's code (saved as
lambda_function.py), and set the Lambda handler to saaf_wrapper.handler.

The response is SAAF's metrics plus:
  result     the model's own return value, when its handler returns normally
  error      "<ExceptionType>: <message>", when its handler raises
  traceback  the full traceback, when its handler raises

Don't edit this file. It must be identical in all 9 functions.
"""
import traceback

from Inspector import Inspector

# Imported once per container, before SAAF starts timing. Any work the model's
# code does at import time is therefore outside the measured runtime, the same
# way for every model.
import lambda_function


def handler(event, context):
    inspector = Inspector()
    inspector.inspectAll()

    try:
        result = lambda_function.lambda_handler(event, context)
        inspector.addAttribute("result", result)
    except Exception as e:
        # Record the failure instead of crashing, so a failed run still
        # returns its SAAF metrics and the exact error for the log.
        inspector.addAttribute("error", f"{type(e).__name__}: {e}")
        inspector.addAttribute("traceback", traceback.format_exc())

    inspector.inspectAllDeltas()
    return inspector.finish()
