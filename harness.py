#!/usr/bin/env python3
"""Guardian review: send one proposal to several AI CLIs, each with a fixed role,
check their evidence against the project brain, and write one summary for the human.

Usage:
  python3 harness.py review PROPOSAL.md [--brain brain] [--config harness.json] [--rounds 1|2]
  python3 harness.py check-quotes FILE.md ...   # verify "quote" (url) pairs against the live page
"""
import argparse, concurrent.futures as cf, datetime, html, json, pathlib, re, shutil, subprocess, sys, tempfile, urllib.request

ROOT = pathlib.Path(__file__).parent


# ---------- providers ----------

def load_brain(brain: pathlib.Path) -> str:
    parts = []
    for f in sorted(brain.rglob("*.md")):
        if f.name.startswith("_"):  # templates are not project knowledge
            continue
        parts.append(f"<file path=\"{f.relative_to(brain)}\">\n{f.read_text()}\n</file>")
    return "\n\n".join(parts)


def final_text(provider: str, raw: str) -> str:
    """CLIs that stream JSON lines: keep only the model's final message."""
    if provider != "codex":
        return raw
    msgs = []
    for line in raw.splitlines():
        try:
            v = json.loads(line)
        except ValueError:
            continue
        if v.get("type") == "item.completed" and v.get("item", {}).get("type") == "agent_message":
            msgs.append(v["item"].get("text", ""))
    return "\n".join(msgs) or raw


def call(providers: dict, choices, prompt: str, timeout: int, exclude=()):
    """Try each provider in order; return (provider, output).
    Skips missing or failing CLIs and any provider in `exclude` (cross-family rule)."""
    errors = []
    for name in ([choices] if isinstance(choices, str) else choices):
        if name in exclude:
            errors.append(f"{name}: excluded (same family as the author)")
            continue
        cmd = [a.replace("{prompt}", prompt) for a in providers[name]]
        if not shutil.which(cmd[0]):
            errors.append(f"{name}: not installed")
            continue
        try:
            r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            errors.append(f"{name}: timed out")
            continue
        if r.returncode == 0 and r.stdout.strip():
            return name, final_text(name, r.stdout)
        errors.append(f"{name}: exit {r.returncode}: {r.stderr.strip()[-300:]}")
    return None, "ALL PROVIDERS FAILED\n" + "\n".join(errors)


# ---------- evidence ----------

def parse_verdict(text: str) -> dict:
    blocks = re.findall(r"```json\s*(\{.*?\})\s*```", text, re.S)
    try:
        v = json.loads(blocks[-1])
        assert v["verdict"] in ("PASS", "FLAG", "BLOCK")
        v.setdefault("findings", [])
        return v
    except Exception:
        return {"verdict": "UNPARSED", "findings": []}


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def check_evidence(findings: list, sources: str) -> list:
    """A finding counts only if its quoted evidence appears verbatim in the brain or proposal."""
    src = norm(sources)
    for f in findings:
        ev = norm(f.get("evidence", ""))
        f["evidence_verified"] = bool(ev) and ev in src
    return findings


def verified_only(v: dict) -> dict:
    return {"verdict": v["verdict"], "findings": [f for f in v["findings"] if f["evidence_verified"]]}


def front_matter(text: str) -> tuple:
    """Optional first lines like `author: claude`. Returns (meta, body)."""
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    if not m:
        return {}, text
    meta = dict(re.findall(r"^(\w+):\s*(.+)$", m.group(1), re.M))
    return meta, m.group(2)


# ---------- review ----------

def review(a):
    cfg = json.loads(pathlib.Path(a.config).read_text())
    meta, proposal = front_matter(pathlib.Path(a.proposal).read_text())
    author = meta.get("author")  # the model that wrote the proposal may not judge it
    brain = load_brain(pathlib.Path(a.brain))
    rules = (ROOT / "guardians" / "_rules.md").read_text()
    sources = brain + proposal
    (ROOT / "runs").mkdir(exist_ok=True)
    run_dir = pathlib.Path(tempfile.mkdtemp(prefix=datetime.datetime.now().strftime("%Y%m%d-%H%M%S-"),
                                            dir=ROOT / "runs"))
    exclude = (author,) if author else ()

    def ask(role, prompt, tag):
        provider, out = call(cfg["providers"], cfg["guardians"][role], prompt, cfg["timeout"], exclude)
        (run_dir / f"{role}{tag}.md").write_text(f"<!-- provider: {provider} -->\n{out}")
        v = parse_verdict(out)
        v["findings"] = check_evidence(v["findings"], sources)
        return role, provider, v

    def round1(role):
        role_prompt = (ROOT / "guardians" / f"{role}.md").read_text()
        return ask(role, f"{role_prompt}\n\n{rules}\n\n<brain>\n{brain}\n</brain>\n\n"
                         f"<proposal>\n{proposal}\n</proposal>\n", "")

    with cf.ThreadPoolExecutor() as ex:
        results = list(ex.map(round1, cfg["guardians"]))

    # Optional second round: each guardian sees the others' verified findings, anonymized,
    # and may withdraw or confirm its own. One round only: more rounds add noise, not accuracy.
    if a.rounds >= 2:
        rebuttal = (ROOT / "guardians" / "_rebuttal.md").read_text()

        def round2(item):
            role, provider, v = item
            if v["verdict"] == "UNPARSED":
                return item
            others = {f"guardian {i+1}": verified_only(ov) for i, (r, _, ov) in enumerate(results) if r != role}
            role_prompt = (ROOT / "guardians" / f"{role}.md").read_text()
            prompt = (f"{role_prompt}\n\n{rules}\n\n{rebuttal}\n\n<brain>\n{brain}\n</brain>\n\n"
                      f"<proposal>\n{proposal}\n</proposal>\n\n<your_round_1>\n{json.dumps(verified_only(v), ensure_ascii=False)}\n</your_round_1>\n\n"
                      f"<other_guardians>\n{json.dumps(others, ensure_ascii=False)}\n</other_guardians>\n")
            return ask(role, prompt, "-round2")

        with cf.ThreadPoolExecutor() as ex:
            results = list(ex.map(round2, results))

    # The synthesizer sees roles, not which company's model said what, and only verified findings.
    verified = {role: verified_only(v) for role, _, v in results}
    dropped = sum(len(v["findings"]) for _, _, v in results) - sum(len(x["findings"]) for x in verified.values())
    synth_prompt = ((ROOT / "guardians" / "_synthesis.md").read_text()
                    + f"\n\n<proposal>\n{proposal}\n</proposal>\n\n<reviews>\n{json.dumps(verified, indent=2, ensure_ascii=False)}\n</reviews>\n")
    provider, summary = call(cfg["providers"], cfg["synthesizer"], synth_prompt, cfg["timeout"], exclude)

    table = "\n".join(f"| {role} | {p or 'FAILED'} | {v['verdict']} | "
                      f"{sum(f['evidence_verified'] for f in v['findings'])}/{len(v['findings'])} |"
                      for role, p, v in results)
    report = (f"# Guardian review: {a.proposal}\n\n"
              + (f"Author: {author} (excluded from judging)\n\n" if author else "")
              + f"| Guardian | Model | Verdict | Findings with verified evidence |\n|---|---|---|---|\n{table}\n\n"
              f"Dropped {dropped} finding(s) whose evidence was not found in the brain or proposal "
              f"(possible hallucination; see the per-guardian files).\n\n## Synthesis ({provider})\n\n{summary}\n")
    (run_dir / "summary.md").write_text(report)
    (run_dir / "verdicts.json").write_text(json.dumps(
        [{"role": r, "provider": p, **v} for r, p, v in results], indent=2, ensure_ascii=False))
    print(report)
    print(f"Saved to {run_dir}")
    return 1 if any(v["verdict"] in ("BLOCK", "UNPARSED") for _, _, v in results) else 0


# ---------- check-quotes ----------

QUOTE_RE = re.compile(r'"([^"\n]{12,})"\s*\((https?://[^\s)]+)\)')


def page_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (guardian-harness quote check)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read(5_000_000).decode("utf-8", "replace")
    raw = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    return norm(html.unescape(re.sub(r"<[^>]+>", " ", raw)))


def check_quotes(a):
    """Every `"quote" (url)` in the files is fetched and searched for. Unverified quotes are listed."""
    bad = 0
    cache = {}
    for path in a.files:
        for quote, url in QUOTE_RE.findall(pathlib.Path(path).read_text()):
            if url not in cache:
                try:
                    cache[url] = page_text(url)
                except Exception as e:  # unreachable page: the quote stays unverified, run goes on
                    cache[url] = f"FETCH FAILED: {e}"
            text = cache[url]
            if text.startswith("FETCH FAILED"):
                status = text
            elif norm(quote) in text:
                status = "OK"
            else:
                status = "NOT ON PAGE"
            if status != "OK":
                bad += 1
            print(f"[{status}] {path}: \"{quote[:60]}\" {url}")
    print(f"{bad} unverified quote(s)")
    return 1 if bad else 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="command", required=True)
    r = sub.add_parser("review")
    r.add_argument("proposal")
    r.add_argument("--brain", default="brain")
    r.add_argument("--config", default=str(ROOT / "harness.json"))
    r.add_argument("--rounds", type=int, default=1, choices=[1, 2])
    r.set_defaults(fn=review)
    c = sub.add_parser("check-quotes")
    c.add_argument("files", nargs="+")
    c.set_defaults(fn=check_quotes)
    a = ap.parse_args()
    sys.exit(a.fn(a))


if __name__ == "__main__":
    main()
