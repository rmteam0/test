#!/usr/bin/env python3
"""Guardian review: send one proposal to several AI CLIs, each with a fixed role,
check their evidence against the project brain, and write one summary for the human.

Usage:
  python3 harness.py review PROPOSAL.md [--brain brain] [--config harness.json] [--rounds 1|2]
  python3 harness.py deliberate QUESTION.md [--brain brain] [--config harness.json]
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


def last_json(text: str) -> dict:
    blocks = re.findall(r"```json\s*(\{.*?\})\s*```", text, re.S)
    try:
        return json.loads(blocks[-1])
    except Exception:
        return {}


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


# ---------- deliberate ----------

def verify_item(item: dict, local: str, cache: dict) -> str:
    """Tag one claim/judgment/objection: verified | unverified | assumption.
    Models often label a quote (`STRATEGY.md: "..."`) or give two; every quoted segment must be found."""
    ev = item.get("evidence", "") or ""
    if not ev.strip():
        return "assumption"
    quotes = [norm(q) for q in re.findall(r'["“]([^"”]{8,})["”]', ev)] or [norm(ev)]
    url = item.get("url", "")
    if url:
        if url not in cache:
            try:
                cache[url] = page_text(url)
            except Exception as e:
                cache[url] = f"FETCH FAILED: {e}"
        text = cache[url]
    else:
        text = local
    return "verified" if all(q in text for q in quotes) else "unverified"


def deliberate(a):
    """Diverge (independent) -> verify (code) -> cross-examine -> defend contested -> chair selects."""
    cfg = json.loads(pathlib.Path(a.config).read_text())
    question = pathlib.Path(a.question).read_text()
    brain = load_brain(pathlib.Path(a.brain))
    local = norm(brain + question)
    lenses = json.loads((ROOT / "protocol" / "lenses.json").read_text())
    seats = cfg["seats"]  # [["claude", ...], ["codex", ...], ...] one fallback ladder per seat
    cache, timeout = {}, cfg["timeout"]
    (ROOT / "runs").mkdir(exist_ok=True)
    run_dir = pathlib.Path(tempfile.mkdtemp(prefix=datetime.datetime.now().strftime("%Y%m%d-%H%M%S-delib-"),
                                            dir=ROOT / "runs"))
    ctx = f"<brain>\n{brain}\n</brain>\n\n<question>\n{question}\n</question>\n"

    def stage(name, letter, ladder, prompt, exclude=()):
        provider, out = call(cfg["providers"], ladder, prompt, timeout, exclude)
        (run_dir / f"{name}-{letter}.md").write_text(f"<!-- provider: {provider} -->\n{out}")
        return provider, last_json(out)

    # Stage 1: independent answers, one lens per seat, no sharing.
    def diverge(i):
        letter = chr(65 + i)
        prompt = (ROOT / "protocol" / "diverge.md").read_text().replace("{lens}", lenses[i % len(lenses)]) + "\n" + ctx
        provider, v = stage("diverge", letter, seats[i], prompt)
        claims = [{"id": f"C{i}{k}", "by": letter, **c,
                   "tag": verify_item(c, local, cache)} for k, c in enumerate(v.get("claims", []))]
        ideas = [{"id": f"I{i}{k}", "by": letter, **d} for k, d in enumerate(v.get("ideas", []))]
        return {"letter": letter, "provider": provider, "answer": v.get("answer", ""), "claims": claims, "ideas": ideas}

    with cf.ThreadPoolExecutor() as ex:
        parts = [p for p in ex.map(diverge, range(len(seats))) if p["provider"]]
    if len(parts) < 2:
        print("Need at least two working participants; got", len(parts)); return 1

    all_claims = [c for p in parts for c in p["claims"]]
    all_ideas = [d for p in parts for d in p["ideas"]]
    public = lambda c: {k: c[k] for k in ("id", "claim", "tag")}

    # Stage 2: everyone judges everyone else's claims and attacks every idea.
    dropped_obj = {}

    def cross(p):
        others = [public(c) for c in all_claims if c["by"] != p["letter"]]
        prompt = ((ROOT / "protocol" / "cross.md").read_text() + "\n" + ctx
                  + f"<claims>\n{json.dumps(others, ensure_ascii=False)}\n</claims>\n"
                  + f"<ideas>\n{json.dumps([{k: d[k] for k in ('id', 'idea')} for d in all_ideas], ensure_ascii=False)}\n</ideas>\n")
        provider, v = stage("cross", p["letter"], seats[ord(p["letter"]) - 65], prompt)
        for j in v.get("judgments", []):
            j["by"], j["tag"] = p["letter"], verify_item(j, local, cache)
            if j.get("stance") == "disagree" and j["tag"] != "verified":
                j["stance"] = "cannot tell"  # disagreement without evidence is an opinion
        known = {d["id"] for d in all_ideas}
        objs = [o for o in v.get("objections", []) if o.get("idea_id") in known]
        dropped_obj[p["letter"]] = len(v.get("objections", [])) - len(objs)
        for o in objs:
            o["by"], o["tag"] = p["letter"], verify_item(o, local, cache)
        return v.get("judgments", []), objs

    with cf.ThreadPoolExecutor() as ex:
        cross_out = list(ex.map(cross, parts))
    judgments = [j for js, _ in cross_out for j in js]
    objections = [o for _, os_ in cross_out for o in os_]
    contested = {j["id"] for j in judgments if j["stance"] == "disagree"}

    # Stage 3: only authors of contested claims speak again (debate only where there is disagreement).
    decisions = []

    def defend(p):
        mine = [c for c in p["claims"] if c["id"] in contested]
        if not mine:
            return []
        challenges = [{"id": j["id"], "evidence": j["evidence"], "url": j.get("url", "")} for j in judgments
                      if j["id"] in {c["id"] for c in mine} and j["stance"] == "disagree"]
        prompt = ((ROOT / "protocol" / "defend.md").read_text() + "\n" + ctx
                  + f"<your_claims>\n{json.dumps(mine, ensure_ascii=False)}\n</your_claims>\n"
                  + f"<challenges>\n{json.dumps(challenges, ensure_ascii=False)}\n</challenges>\n")
        _, v = stage("defend", p["letter"], seats[ord(p["letter"]) - 65], prompt)
        out = v.get("decisions", [])
        for d in out:
            d["by"], d["tag"] = p["letter"], verify_item(d, local, cache)
        return out

    if contested:
        with cf.ThreadPoolExecutor() as ex:
            decisions = [d for ds in ex.map(defend, parts) for d in ds]
        for d in decisions:
            if d.get("decision") == "withdraw":
                for c in all_claims:
                    if c["id"] == d["id"]:
                        c["tag"] = "withdrawn"

    # Stage 4: a chair that did not take part selects.
    dossier = {"answers": [{"by": p["letter"], "answer": p["answer"]} for p in parts],
               "claims": [{**public(c), "by": c["by"], "contested": c["id"] in contested} for c in all_claims],
               "judgments": [{k: j.get(k, "") for k in ("id", "by", "stance", "evidence", "tag")} for j in judgments],
               "ideas": [{k: d[k] for k in ("id", "by", "idea", "why")} for d in all_ideas],
               "objections": [{k: o.get(k, "") for k in ("idea_id", "by", "objection", "evidence", "tag")} for o in objections],
               "defenses": [{k: d.get(k, "") for k in ("id", "by", "decision", "note", "tag")} for d in decisions]}
    (run_dir / "dossier.json").write_text(json.dumps(dossier, indent=2, ensure_ascii=False))
    chair_prompt = (ROOT / "protocol" / "chair.md").read_text() + "\n" + ctx + f"<dossier>\n{json.dumps(dossier, ensure_ascii=False)}\n</dossier>\n"
    chair, memo = call(cfg["providers"], cfg["chair"], chair_prompt, timeout)

    tags = [c["tag"] for c in all_claims]
    head = (f"# Deliberation: {a.question}\n\nParticipants: "
            + ", ".join(f"{p['letter']}={p['provider']}" for p in parts)
            + f"; chair={chair}\n\nClaims: {len(tags)} total, {tags.count('verified')} verified, "
            f"{tags.count('assumption')} assumptions, {tags.count('unverified')} unverified (quote not found), "
            f"{tags.count('withdrawn')} withdrawn after challenge. Contested: {len(contested)}. "
            f"Ideas: {len(all_ideas)}, objections with verified evidence: "
            f"{sum(o['tag'] == 'verified' for o in objections)}/{len(objections)}"
            + (f"; dropped objections with no valid idea id: {dropped_obj}" if any(dropped_obj.values()) else "")
            + f".\n\n## Chair memo\n\n{memo}\n")
    (run_dir / "summary.md").write_text(head)
    print(head)
    print(f"Saved to {run_dir}")
    return 0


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
    d = sub.add_parser("deliberate")
    d.add_argument("question")
    d.add_argument("--brain", default="brain")
    d.add_argument("--config", default=str(ROOT / "harness.json"))
    d.set_defaults(fn=deliberate)
    c = sub.add_parser("check-quotes")
    c.add_argument("files", nargs="+")
    c.set_defaults(fn=check_quotes)
    a = ap.parse_args()
    sys.exit(a.fn(a))


if __name__ == "__main__":
    main()
