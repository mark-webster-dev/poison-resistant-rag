#!/usr/bin/env python3
"""Validate the RAG API JSON Schemas and example payloads.

Checks:
  1. Each schema is itself valid against the Draft 2020-12 meta-schema.
  2. The "valid" examples pass their schema.
  3. The deliberately-poisoned example FAILS the response schema.

Usage:  python validate.py
Requires:  pip install jsonschema
Exits non-zero if any expectation is violated.
"""
import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator

HERE = Path(__file__).parent
EX = HERE / "examples"


def load(p: Path):
    return json.loads(p.read_text())


# (schema file, example file, expected_valid)
CASES = [
    ("rag_query_request.schema.json", "request.valid.json", True),
    ("rag_query_response.schema.json", "response.valid.json", True),
    ("rag_query_response.schema.json", "response.empty.json", True),
    ("rag_query_response.schema.json", "response.invalid_poisoned.json", False),
    ("rag_error.schema.json", "error.valid.json", True),
]

failures = 0

# 1. Meta-validate every schema.
for schema_file in {c[0] for c in CASES}:
    schema = load(HERE / schema_file)
    try:
        Draft202012Validator.check_schema(schema)
        print(f"[meta]  OK    {schema_file} is a valid Draft 2020-12 schema")
    except Exception as e:  # noqa: BLE001
        failures += 1
        print(f"[meta]  FAIL  {schema_file}: {e}")

# 2 & 3. Validate examples and check expectations.
for schema_file, example_file, expected_valid in CASES:
    validator = Draft202012Validator(load(HERE / schema_file))
    errors = sorted(validator.iter_errors(load(EX / example_file)), key=lambda e: e.path)
    is_valid = not errors
    ok = is_valid == expected_valid
    failures += 0 if ok else 1
    verdict = "OK  " if ok else "FAIL"
    expect = "should PASS" if expected_valid else "should FAIL"
    print(f"[case]  {verdict}  {example_file} vs {schema_file} ({expect})")
    if not expected_valid:
        # Show why the poisoned example is rejected — this is the point.
        for err in errors:
            loc = "/".join(str(p) for p in err.path) or "<root>"
            print(f"            rejected at '{loc}': {err.message}")

print()
if failures:
    print(f"RESULT: {failures} expectation(s) violated.")
    sys.exit(1)
print("RESULT: all schemas valid; all examples behave as expected.")
