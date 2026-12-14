#!/usr/bin/env python3
"""Stands in for an AI CLI: reads the prompt on stdin and prints a canned review."""
import sys
prompt = sys.stdin.read()
if "Role: Synthesizer" in prompt:
    print("Decision needed: drop the enterprise SSO feature.")
else:
    print('''Review done.
```json
{"verdict": "BLOCK", "findings": [
 {"claim": "breaks non-goal", "evidence": "no enterprise features", "severity": "high", "fix": "drop SSO"},
 {"claim": "invented fact", "evidence": "competitor X raised $50M", "severity": "high", "fix": "-"}],
 "questions": []}
```''')
