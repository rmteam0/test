#!/usr/bin/env python3
"""Guardian review: send one proposal to several AI CLIs, each with a fixed role,
check their evidence against the project brain, and write one summary for the human.

Usage: python3 harness.py review PROPOSAL.md [--brain brain] [--config harness.json]
"""
import argparse, concurrent.futures as cf, datetime, json, pathlib, re, shutil, subprocess, sys, tempfile

ROOT = pathlib.Path(__file__).parent


def load_brain(brain: pathlib.Path) -> str:
    parts = []
    for f in sorted(brain.rglob("*.md")):
        if f.name.startswith("_"):  # templates are not project knowledge
            continue
        parts.append(f"<file path=\"{f.relative_to(brain)}\">\n{f.read_text()}\n</file>")
    return "\n\n".join(parts)


def call(providers: dict, choices, prompt: str, timeout: int):
    """Try each provider in order; return (provider, output). Skips missing or failing CLIs."""
    errors = []
    for name in ([choices] if isinstance(choices, str) else choices):
        cmd = providers[name]
        if not shutil.which(cmd[0]):
            errors.append(f"{name}: not installed")
            continue
        try:
            r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            errors.append(f"{name}: timed out")
            continue
        if r.returncode == 0 and r.stdout.strip():
            return name, r.stdout
        errors.append(f"{name}: exit {r.returncode}: {r.stderr.strip()[-300:]}")
    return None, "ALL PROVIDERS FAILED\n" + "\n".join(errors)


def parse_verdict(text: str) -> dict:
    blocks = re.findall(r"```json\s*(\{.*?\})\s*```", text, re.S)
    try:
        v = json.loads(blocks[-1])
        assert v["verdict"] in ("PASS", "FLAG", "BLOCK")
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["review"])
    ap.add_argument("proposal")
    ap.add_argument("--brain", default="brain")
    ap.add_argument("--config", default=str(ROOT / "harness.json"))
    a = ap.parse_args()

    cfg = json.loads(pathlib.Path(a.config).read_text())
    proposal = pathlib.Path(a.proposal).read_text()
    brain = load_brain(pathlib.Path(a.brain))
    rules = (ROOT / "guardians" / "_rules.md").read_text()
    (ROOT / "runs").mkdir(exist_ok=True)
    run_dir = pathlib.Path(tempfile.mkdtemp(prefix=datetime.datetime.now().strftime("%Y%m%d-%H%M%S-"),
                                            dir=ROOT / "runs"))

    def review(role):
        role_prompt = (ROOT / "guardians" / f"{role}.md").read_text()
        prompt = (f"{role_prompt}\n\n{rules}\n\n<brain>\n{brain}\n</brain>\n\n"
                  f"<proposal>\n{proposal}\n</proposal>\n")
        provider, out = call(cfg["providers"], cfg["guardians"][role], prompt, cfg["timeout"])
        (run_dir / f"{role}.md").write_text(f"<!-- provider: {provider} -->\n{out}")
        v = parse_verdict(out)
        v["findings"] = check_evidence(v.get("findings", []), brain + proposal)
        return role, provider, v

    with cf.ThreadPoolExecutor() as ex:
        results = list(ex.map(review, cfg["guardians"]))

    # The synthesizer sees roles, not which company's model said what, and only verified findings.
    verified = {role: {"verdict": v["verdict"],
                       "findings": [f for f in v["findings"] if f["evidence_verified"]]}
                for role, _, v in results}
    dropped = sum(len(v["findings"]) for _, _, v in results) - sum(len(x["findings"]) for x in verified.values())
    synth_prompt = ((ROOT / "guardians" / "_synthesis.md").read_text()
                    + f"\n\n<proposal>\n{proposal}\n</proposal>\n\n<reviews>\n{json.dumps(verified, indent=2, ensure_ascii=False)}\n</reviews>\n")
    provider, summary = call(cfg["providers"], cfg["synthesizer"], synth_prompt, cfg["timeout"])

    table = "\n".join(f"| {role} | {p or 'FAILED'} | {v['verdict']} | "
                      f"{sum(f['evidence_verified'] for f in v['findings'])}/{len(v['findings'])} |"
                      for role, p, v in results)
    report = (f"# Guardian review: {a.proposal}\n\n| Guardian | Model | Verdict | Findings with verified evidence |\n"
              f"|---|---|---|---|\n{table}\n\nDropped {dropped} finding(s) whose evidence was not found "
              f"in the brain or proposal (possible hallucination; see the per-guardian files).\n\n"
              f"## Synthesis ({provider})\n\n{summary}\n")
    (run_dir / "summary.md").write_text(report)
    (run_dir / "verdicts.json").write_text(json.dumps(
        [{"role": r, "provider": p, **v} for r, p, v in results], indent=2, ensure_ascii=False))
    print(report)
    print(f"Saved to {run_dir}")
    sys.exit(1 if any(v["verdict"] in ("BLOCK", "UNPARSED") for _, _, v in results) else 0)


if __name__ == "__main__":
    main()
