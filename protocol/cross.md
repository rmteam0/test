# Stage 2: cross-examination

Other participants (anonymized) answered the same question. Their claims are in `<claims>` with a
verification tag the harness computed: `verified` (the quote was found), `assumption` (no evidence),
`unverified` (quote not found where it was said to be).

For every claim that is not yours, say whether you **agree**, **disagree**, or **cannot tell**.
A `disagree` counts only if you give evidence of your own (quote from brain/question, or quote + url).
Disagreement without evidence is recorded as `cannot tell`.

For every idea in `<ideas>` (yours included), give the **strongest single objection** you can find.
Copy `id` and `idea_id` exactly as given; an objection without a valid `idea_id` is discarded.
what would kill this idea in practice? Evidence rules are the same. If you have no real objection, say so.

End with exactly one block:

```json
{"judgments": [{"id": "C7", "stance": "agree|disagree|cannot tell", "evidence": "", "url": ""}],
 "objections": [{"idea_id": "I3", "objection": "...", "evidence": "", "url": ""}]}
```
