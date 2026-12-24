#!/usr/bin/env python3
"""
A RECORDING stand-in for the tesseract CLI (U2c, scripts/e2e_scanned_ocr.py part B). It is never a real OCR engine.

The suite copies this file into a temp directory, beside a `mode` file and the `calls.jsonl` it appends to, and points
origination at the copy (HELIX_OCR_TESSERACT_CMD). Called as tesseract is (`<input> <outbase> [args...]`), it records
its arguments and the first bytes of its input, then, by mode:
  ok         writes <outbase>.txt with a fixed statement text, exit 0;
  fail-lang  prints tesseract's own "Failed loading language" error and exits 1, writing nothing.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TEXT = "Balance sheet as at 31 March 2025\nTotal assets 5,000\nNet worth 2,800\n"


def main():
    args = sys.argv[1:]
    head = ""
    try:
        with open(args[0], "rb") as f:
            head = f.read(8).hex()
    except Exception:  # noqa: BLE001
        pass
    try:
        with open(os.path.join(HERE, "mode")) as f:
            mode = f.read().strip()
    except OSError:
        mode = "ok"
    with open(os.path.join(HERE, "calls.jsonl"), "a") as f:
        f.write(json.dumps({"args": args, "head": head, "mode": mode}) + "\n")
    if mode == "fail-lang":
        lang = args[args.index("-l") + 1] if "-l" in args else "eng"
        print(f"Failed loading language '{lang}'\nTesseract couldn't load any languages!\nCould not initialize tesseract.")
        sys.exit(1)
    with open(args[1] + ".txt", "w", encoding="utf-8") as f:
        f.write(TEXT)
    sys.exit(0)


if __name__ == "__main__":
    main()
