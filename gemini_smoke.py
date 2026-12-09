"""Verify one Gemini claim using the fictional A17 results fixture."""

import argparse
import json

from desk import analyze
from fact_check import CLAIM_FIELDS, verify_claim
from gemini_client import MODEL, add_key_option, generate_json, read_key, run_cli


def run_smoke(api_key):
    practice = analyze("A17")
    expected = next(fact for fact in practice["facts"] if fact["metric"] == "Net profit")
    document = next(doc for doc in practice["documents"] if doc["id"] == expected["source"])
    evidence = {"citation_id": document["id"], "text": document["text"]}
    prompt = (
        "Extract the reported year-over-year change in net profit from the fictional "
        "filing below. Copy its citation ID exactly. Keep the direction separate from "
        "the positive magnitude in percentage units. Use only the supplied filing.\n"
        + json.dumps(evidence)
    )
    claim = generate_json(api_key, prompt, CLAIM_FIELDS)
    return {"dataset": practice["dataset"], "model": MODEL, "verified_claim": verify_claim(claim, expected)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_key_option(parser)
    args = parser.parse_args()
    api_key = read_key(parser, args.prompt_key)
    return run_cli(lambda: run_smoke(api_key))


if __name__ == "__main__":
    raise SystemExit(main())
