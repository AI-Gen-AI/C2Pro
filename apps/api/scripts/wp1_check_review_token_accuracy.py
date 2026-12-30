"""Offline WP1 acceptance check for a single billed Gate 0 OpenAI receipt.

G2 supplies the estimated and billed input counts from the SAME governed
invocation (review_provider_call). This script cannot invoke any provider.
Run from apps/api: python -m scripts.wp1_check_review_token_accuracy \
    --model MODEL --estimated-input-tokens N --billed-input-tokens N
"""
from __future__ import annotations

import argparse
import json
from decimal import Decimal

from src.core.ai.review.contracts import input_token_delta


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--estimated-input-tokens", required=True, type=int)
    parser.add_argument("--billed-input-tokens", required=True, type=int)
    args = parser.parse_args()
    delta = input_token_delta(args.estimated_input_tokens, args.billed_input_tokens)
    passed = abs(delta) <= Decimal("0.15")
    print(json.dumps({
        "model": args.model,
        "estimated_input_tokens": args.estimated_input_tokens,
        "billed_input_tokens": args.billed_input_tokens,
        "relative_input_error_pct": str(delta * 100),
        "within_15_percent": passed,
    }))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
