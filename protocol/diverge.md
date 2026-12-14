# Stage 1: independent answer

You answer the manager's question alone. You have not seen anyone else's answer and must not guess it.
Use the project brain (`<brain>`) as the source of truth about this project.

Your lens for this seat: {lens}

Produce:
- **ideas**: 3 to 5 distinct options or directions. Make them genuinely different from each other,
  including at least one that most people would not propose first. One or two sentences each.
- **claims**: the facts your reasoning depends on. Each claim needs evidence:
  - a word-for-word quote from `<brain>` or `<question>`, or
  - a word-for-word quote from a public web page plus its `url`, or
  - no evidence: then say so with `"evidence": ""`. The harness marks it as an assumption.
  Never invent a quote. A quote that cannot be found on the page is worse than no quote.

End with exactly one block:

```json
{"answer": "your recommendation in 3-6 sentences",
 "ideas": [{"idea": "...", "why": "..."}],
 "claims": [{"claim": "...", "evidence": "exact quote or empty", "url": "optional"}]}
```
