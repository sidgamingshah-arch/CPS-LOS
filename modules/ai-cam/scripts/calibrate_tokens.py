"""Measure the local token estimator against a real tokeniser.

The estimator in ``cam.common.tokens`` is calibrated against one defensible
figure — the published ~4 characters per token for English prose — because a real
tokeniser is not always reachable: ``tiktoken`` fetches its encoding file on first
use, which an air-gapped deployment cannot do. This script closes that gap
wherever a tokeniser IS available, and prints the error on the platform's own
prompts rather than on toy strings.

    pip install tiktoken            # needs one-off network for the encoding
    python scripts/calibrate_tokens.py

With ANTHROPIC_API_KEY set it also samples the model API's own count, which is
the only truly authoritative number:

    python scripts/calibrate_tokens.py --api --sample 5
"""
from __future__ import annotations

import argparse
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from cam.common.tokens import heuristic_count  # noqa: E402


def corpus() -> list[tuple[str, str]]:
    """The real thing: every seeded section prompt, plus the standing rules."""
    from cam.baseline.content import GLOBAL_RULES
    from cam.baseline.prompts import SECTIONS

    items = [(s["section_code"], s["prompt_text"]) for s in SECTIONS]
    items.append(("global_standing_rules", GLOBAL_RULES))
    return items


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", action="store_true",
                    help="also sample the Anthropic count_tokens API (needs a key)")
    ap.add_argument("--sample", type=int, default=3, help="how many prompts to sample via --api")
    args = ap.parse_args()

    try:
        import tiktoken
        enc = tiktoken.get_encoding("cl100k_base")
    except Exception as exc:
        print(f"no tiktoken encoding available ({type(exc).__name__}); "
              "install tiktoken with network access to run this comparison")
        enc = None

    items = corpus()
    print(f"{'prompt':30} {'chars':>7} {'/4':>7} {'local':>7} {'bpe':>7} {'err%':>7}")
    tot_old = tot_local = tot_bpe = 0
    for code, text in items:
        chars, old, local = len(text), len(text) // 4, heuristic_count(text)
        bpe = len(enc.encode(text)) if enc else 0
        err = (local - bpe) / bpe * 100 if bpe else 0.0
        tot_old += old
        tot_local += local
        tot_bpe += bpe
        print(f"{code:30} {chars:7} {old:7} {local:7} {bpe:7} {err:+6.1f}%" if enc
              else f"{code:30} {chars:7} {old:7} {local:7} {'-':>7} {'-':>7}")
    if enc:
        print(f"\n{'TOTAL':30} {'':7} {tot_old:7} {tot_local:7} {tot_bpe:7} "
              f"{(tot_local - tot_bpe) / tot_bpe * 100:+6.1f}%")
        print(f"the divide-by-four rule is {(tot_old - tot_bpe) / tot_bpe * 100:+.1f}% "
              "against the same tokeniser")

    if args.api:
        key = os.environ.get("ANTHROPIC_API_KEY", "")
        if not key:
            print("\n--api given but ANTHROPIC_API_KEY is unset; skipping")
            return 0
        import anthropic
        client = anthropic.Anthropic(api_key=key)
        print("\nagainst the model API's own count:")
        for code, text in items[:args.sample]:
            counted = client.messages.count_tokens(
                model=os.environ.get("CAM_GENAI_MODEL", "claude-sonnet-4-5"),
                messages=[{"role": "user", "content": text}]).input_tokens
            local = heuristic_count(text)
            print(f"  {code:30} api={counted:7} local={local:7} "
                  f"{(local - counted) / counted * 100:+6.1f}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
