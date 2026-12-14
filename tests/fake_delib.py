#!/usr/bin/env python3
"""Stands in for an AI CLI across all deliberate stages. The seat is taken from argv[1]."""
import json, sys
seat = sys.argv[1]
prompt = sys.stdin.read()
if "Stage 1" in prompt:
    out = {"answer": f"answer from seat {seat}",
           "ideas": [{"idea": f"idea {seat}", "why": "because"}],
           "claims": [{"claim": "offline is protected", "evidence": "no data leaves the laptop", "url": ""},
                      {"claim": "made up", "evidence": "the market is worth 9 billion", "url": ""},
                      {"claim": "guess", "evidence": "", "url": ""}]}
elif "Stage 2" in prompt:
    claims = json.loads(prompt.split("<claims>")[-1].split("</claims>")[0])
    ideas = json.loads(prompt.split("<ideas>")[-1].split("</ideas>")[0])
    out = {"judgments": [{"id": claims[0]["id"], "stance": "disagree", "evidence": "no data leaves the laptop", "url": ""},
                         {"id": claims[1]["id"], "stance": "disagree", "evidence": "", "url": ""}],
           "objections": [{"idea_id": ideas[0]["id"], "objection": "too big", "evidence": "", "url": ""}]}
elif "Stage 3" in prompt:
    mine = json.loads(prompt.split("<your_claims>")[-1].split("</your_claims>")[0])
    out = {"decisions": [{"id": mine[0]["id"], "decision": "withdraw", "evidence": "", "url": "", "note": "fair"}]}
else:
    print("CHAIR MEMO"); sys.exit(0)
print("```json\n" + json.dumps(out) + "\n```")
