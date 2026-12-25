#!/usr/bin/env python3
"""
U3 lane c (b), round 2 — e2e_industry_outlook's private stage G, run in the regression: the same suite with --private
(its own private stack and a scripted provider), so the fenced-note, citation and withheld-echo cases run whenever the
jars are built. Without a built jar the private stack cannot boot and the suite says so.

Run:  python3 scripts/e2e_industry_outlook_private.py
"""
import os
import runpy
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.argv = [os.path.join(HERE, "e2e_industry_outlook.py"), "--private"]
runpy.run_path(sys.argv[0], run_name="__main__")
