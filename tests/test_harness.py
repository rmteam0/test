import json, pathlib, subprocess, sys, tempfile, unittest
from unittest import mock

ROOT = pathlib.Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
import harness

FAKE = [sys.executable, str(ROOT / "tests" / "fake_cli.py")]


class GuardianReview(unittest.TestCase):
    def run_review(self, providers, guardians, proposal="Add enterprise SSO.", extra=()):
        with tempfile.TemporaryDirectory() as d:
            d = pathlib.Path(d)
            (d / "brain").mkdir()
            (d / "brain" / "STRATEGY.md").write_text("## Non-goals\n- no enterprise features before launch\n")
            (d / "proposal.md").write_text(proposal)
            cfg = {"providers": providers, "guardians": guardians, "synthesizer": ["fake"], "timeout": 30}
            (d / "cfg.json").write_text(json.dumps(cfg))
            r = subprocess.run([sys.executable, str(ROOT / "harness.py"), "review", str(d / "proposal.md"),
                                "--brain", str(d / "brain"), "--config", str(d / "cfg.json"), *extra],
                               capture_output=True, text=True)
            run_dir = pathlib.Path(r.stdout.strip().splitlines()[-1].removeprefix("Saved to "))
            return r, json.loads((run_dir / "verdicts.json").read_text()), run_dir

    def test_unverified_evidence_is_dropped_and_block_fails(self):
        r, verdicts, _ = self.run_review({"fake": FAKE}, {"strategy": ["fake"]})
        self.assertEqual(r.returncode, 1)
        found = {f["evidence"]: f["evidence_verified"] for f in verdicts[0]["findings"]}
        self.assertEqual(found, {"no enterprise features": True, "competitor X raised $50M": False})
        self.assertIn("Dropped 1 finding", r.stdout)

    def test_falls_back_when_first_cli_missing(self):
        _, verdicts, _ = self.run_review({"missing": ["no-such-cli-xyz"], "fake": FAKE},
                                         {"strategy": ["missing", "fake"]})
        self.assertEqual(verdicts[0]["provider"], "fake")

    def test_author_is_excluded_from_judging(self):
        _, verdicts, _ = self.run_review({"fake": FAKE, "fake2": FAKE}, {"strategy": ["fake", "fake2"]},
                                         proposal="---\nauthor: fake\n---\nAdd enterprise SSO.")
        self.assertEqual(verdicts[0]["provider"], "fake2")

    def test_second_round_writes_rebuttal_files(self):
        _, verdicts, run_dir = self.run_review({"fake": FAKE}, {"strategy": ["fake"], "logic": ["fake"]},
                                               extra=["--rounds", "2"])
        self.assertTrue((run_dir / "strategy-round2.md").exists())
        self.assertIn("Round 2 seen.", (run_dir / "strategy-round2.md").read_text())
        self.assertNotIn("Round 2 seen.", (run_dir / "strategy.md").read_text())


class Helpers(unittest.TestCase):
    def test_codex_jsonl_keeps_only_agent_message(self):
        raw = ('{"type":"thread.started","thread_id":"t"}\n'
               '{"type":"item.completed","item":{"type":"reasoning","text":"hmm"}}\n'
               '{"type":"item.completed","item":{"type":"agent_message","text":"final answer"}}\n')
        self.assertEqual(harness.final_text("codex", raw), "final answer")
        self.assertEqual(harness.final_text("claude", "plain"), "plain")

    def test_check_quotes_fetches_and_compares(self):
        with tempfile.TemporaryDirectory() as d:
            f = pathlib.Path(d) / "acme.md"
            f.write_text('- "Real-time cloud sync between devices" (https://example.com/a)\n'
                         '- "Acme raised fifty million dollars" (https://example.com/a)\n')
            with mock.patch.object(harness, "page_text", return_value="features: real-time cloud sync between devices."):
                with mock.patch("builtins.print") as p:
                    code = harness.check_quotes(mock.Mock(files=[str(f)]))
            self.assertEqual(code, 1)
            statuses = [c.args[0][:14] for c in p.call_args_list]
            self.assertEqual(statuses[:2], ["[OK] " + str(f)[:9], "[NOT ON PAGE] "])


if __name__ == "__main__":
    unittest.main()
