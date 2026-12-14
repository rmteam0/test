import json, pathlib, subprocess, sys, tempfile, unittest

ROOT = pathlib.Path(__file__).parent.parent
FAKE = [sys.executable, str(ROOT / "tests" / "fake_cli.py")]


class GuardianReview(unittest.TestCase):
    def run_review(self, providers, guardians):
        with tempfile.TemporaryDirectory() as d:
            d = pathlib.Path(d)
            (d / "brain").mkdir()
            (d / "brain" / "STRATEGY.md").write_text("## Non-goals\n- no enterprise features before launch\n")
            (d / "proposal.md").write_text("Add enterprise SSO.")
            cfg = {"providers": providers, "guardians": guardians, "synthesizer": ["fake"], "timeout": 30}
            (d / "cfg.json").write_text(json.dumps(cfg))
            r = subprocess.run([sys.executable, str(ROOT / "harness.py"), "review", str(d / "proposal.md"),
                                "--brain", str(d / "brain"), "--config", str(d / "cfg.json")],
                               capture_output=True, text=True)
            run_dir = pathlib.Path(r.stdout.strip().splitlines()[-1].removeprefix("Saved to "))
            return r, json.loads((run_dir / "verdicts.json").read_text())

    def test_unverified_evidence_is_dropped_and_block_fails(self):
        r, verdicts = self.run_review({"fake": FAKE}, {"strategy": ["fake"]})
        self.assertEqual(r.returncode, 1)
        found = {f["evidence"]: f["evidence_verified"] for f in verdicts[0]["findings"]}
        self.assertEqual(found, {"no enterprise features": True, "competitor X raised $50M": False})
        self.assertIn("Dropped 1 finding", r.stdout)

    def test_falls_back_when_first_cli_missing(self):
        r, verdicts = self.run_review({"missing": ["no-such-cli-xyz"], "fake": FAKE},
                                      {"strategy": ["missing", "fake"]})
        self.assertEqual(verdicts[0]["provider"], "fake")


if __name__ == "__main__":
    unittest.main()
