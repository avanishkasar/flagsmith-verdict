"""Offline tests for fsx. A fake `flagsmith` binary answers CLI calls from a JSON fixture
and records every call, so the safety gates are tested without a Flagsmith account.

    python -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FSX = ROOT / "skills" / "flagsmith-experiment-to-rollout" / "scripts" / "fsx.py"
sys.path.insert(0, str(FSX.parent))
import fsx  # noqa: E402

ENV = "envKEY123"
RESULTS = {
    "srm_p_value": 0.62,
    "metrics": [{
        "metric_id": 7,
        "variants": {"control": {"n": 800, "sum": 96, "sum_squares": 96},
                     "three_field": {"n": 790, "sum": 160, "sum_squares": 160}},
        "inference": {"control": None, "three_field": {
            "lift": 0.69, "ci_low": 0.31, "ci_high": 1.08, "chance_to_win": 0.9997}},
    }],
}

FAKE_CLI = textwrap.dedent(r'''
    #!/usr/bin/env python3
    import json, os, sys
    args = [a for a in sys.argv[1:] if a not in ("--json", "--no-input", "--yes")]
    log = os.environ["FAKE_LOG"]
    body = sys.stdin.read() if "--input" in args else None
    with open(log, "a") as fh: fh.write(json.dumps({"args": args, "body": body}) + "\n")
    fx = json.load(open(os.environ["FAKE_FIXTURE"]))
    for prefix, out in fx.items():
        if " ".join(args).startswith(prefix):
            print(json.dumps(out)); sys.exit(0)
    print(json.dumps({"ok": True})); sys.exit(0)
''').lstrip()


class FsxHarness(unittest.TestCase):
    """Runs fsx as a subprocess against the fake CLI, in a temp working dir."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        script = self.tmp / "flagsmith.py"
        script.write_text(FAKE_CLI)
        if os.name == "nt":  # Windows can't exec a shebang script; wrap it in a .cmd
            self.bin = self.tmp / "flagsmith.cmd"
            self.bin.write_text(f'@"{sys.executable}" "{script}" %*\r\n')
        else:
            self.bin = self.tmp / "flagsmith"
            self.bin.write_text(FAKE_CLI.replace("#!/usr/bin/env python3", f"#!{sys.executable}", 1))
            self.bin.chmod(self.bin.stat().st_mode | stat.S_IEXEC)
        self.log = self.tmp / "calls.jsonl"
        self.fixture = self.tmp / "fixture.json"
        self.set_fixture(env_name="Development")

    def set_fixture(self, env_name: str) -> None:
        base = f"api api/v1/environments/{ENV}"
        self.fixture.write_text(json.dumps({
            "--version": "flagsmith version v2.1.0",
            "config": {"environment": {"value": ENV, "source": "config"}},
            f"environment get {ENV}": {"name": env_name, "api_key": ENV},
            f"{base}/warehouse-connections/": [],
            "feature list": [],
            "feature get signup_form_length": {"id": 11, "name": "signup_form_length",
                                               "variants": [{"id": 101, "key": "three_field"}]},
            "flag get signup_form_length": {"enabled": True, "value": "control",
                                            "variants": [{"id": 101, "key": "three_field", "weight": 0}]},
            f"{base}/experiment-metrics/ -X GET": {"results": []},
            f"{base}/experiment-metrics/ -X POST": {"id": 7},
            f"{base}/experiments/?q=signup_form_length": {"results": []},
            f"{base}/experiments/ -X POST": {"id": 42, "status": "created"},
            f"{base}/experiments/42/start/": {"status": "running"},
            f"{base}/experiments/42/results/refresh/": {},
            f"{base}/experiments/42/results/": {"results": {"as_of": "t", "payload": RESULTS}},
            f"{base}/experiments/42/ -X GET": {"experiment_rollout": {"multivariate_feature_state_values": [
                {"multivariate_feature_option": 101, "percentage_allocation": 50}]}},
            f"{base}/experiments/42/complete/": {"status": "completed"},
        }))

    def fsx(self, *args: str) -> tuple[int, dict]:
        env = {**{k: v for k, v in os.environ.items() if not k.startswith(("FSX_", "FLAGSMITH_"))}, "FLAGSMITH_BIN": str(self.bin), "FAKE_LOG": str(self.log),
               "FAKE_FIXTURE": str(self.fixture), "PATH": f"{self.tmp}{os.pathsep}{os.environ['PATH']}"}
        p = subprocess.run([sys.executable, str(FSX), *args], cwd=self.tmp, env=env,
                           capture_output=True, text=True, timeout=60)
        lines = [l for l in p.stdout.splitlines() if l.strip()]
        self.assertEqual(len(lines), 1, f"fsx must print exactly one line, got: {p.stdout!r} {p.stderr!r}")
        return p.returncode, json.loads(lines[0])

    def calls(self) -> list[dict]:
        return [json.loads(l) for l in self.log.read_text().splitlines()] if self.log.exists() else []

    def plan(self) -> str:
        p = self.tmp / "plan.json"
        p.write_text(json.dumps({"feature": "signup_form_length", "hypothesis": "h",
                                 "event": "signup_completed",
                                 "variants": [{"key": "three_field", "weight": 50}]}))
        return str(p)


class TestLifecycle(FsxHarness):
    def test_full_happy_path(self) -> None:
        self.assertEqual(self.fsx("preflight")[1]["prod"], False)
        code, out = self.fsx("create", "--plan", self.plan())
        self.assertEqual((code, out["experiment_id"], out["variants"]), (0, 42, {"three_field": 101}))
        exp_body = next(json.loads(c["body"]) for c in self.calls()
                        if c["body"] and "experiments/" in c["args"][1] and "POST" in c["args"])
        self.assertEqual(exp_body["experiment_rollout"]["multivariate_feature_state_values"],
                         [{"multivariate_feature_option": 101, "percentage_allocation": 50.0}])
        self.assertEqual(self.fsx("start", "--confirm", "42")[1]["status"], "running")
        out = self.fsx("status", "--refresh", "--wait", "0")[1]
        self.assertEqual((out["verdict"], out["ship"]), ("SHIP_VARIANT", "three_field"))
        code, out = self.fsx("ship", "--decision", "variant", "--variant", "three_field", "--confirm", "42")
        self.assertEqual((code, out["status"]), (0, "completed"))
        ledger = [json.loads(l) for l in (self.tmp / ".verdict/ledger.jsonl").read_text().splitlines()]
        self.assertEqual([r["action"] for r in ledger], ["create", "start", "ship"])
        self.assertEqual(ledger[-1]["verdict"]["verdict"], "SHIP_VARIANT")


class TestSafetyGates(FsxHarness):
    def _created(self) -> None:
        self.fsx("preflight"); self.fsx("create", "--plan", self.plan())

    def test_start_refuses_wrong_confirm_and_makes_no_call(self) -> None:
        self._created()
        before = len(self.calls())
        code, out = self.fsx("start", "--confirm", "41")
        self.assertNotEqual(code, 0)
        self.assertEqual(out["error"], "approval mismatch for start")
        self.assertEqual(len(self.calls()), before, "a refused gate must not touch Flagsmith")

    def test_ship_refused_without_a_ship_verdict(self) -> None:
        self._created(); self.fsx("start", "--confirm", "42")
        code, out = self.fsx("ship", "--decision", "variant", "--variant", "three_field", "--confirm", "42")
        self.assertNotEqual(code, 0)
        self.assertEqual(out["error"], "ship does not match the latest verdict")

    def test_ship_refused_when_shipping_the_loser(self) -> None:
        self._created(); self.fsx("start", "--confirm", "42"); self.fsx("status")
        code, out = self.fsx("ship", "--decision", "control", "--confirm", "42")
        self.assertNotEqual(code, 0)
        self.assertEqual(out["allowed"], "three_field")

    def test_override_is_allowed_but_logged(self) -> None:
        self._created(); self.fsx("start", "--confirm", "42")
        code, _ = self.fsx("ship", "--decision", "disable", "--confirm", "42",
                           "--override", "legal asked us to pull it")
        self.assertEqual(code, 0)
        last = json.loads((self.tmp / ".verdict/ledger.jsonl").read_text().splitlines()[-1])
        self.assertEqual(last["override"], "legal asked us to pull it")

    def test_production_is_refused_without_allow_prod(self) -> None:
        self.set_fixture(env_name="Production")
        self.assertTrue(self.fsx("preflight")[1]["prod"])
        code, out = self.fsx("create", "--plan", self.plan())
        self.assertNotEqual(code, 0)
        self.assertIn("production", out["error"])

    def test_keyless_variant_rejected(self) -> None:
        self.fsx("preflight")
        p = self.tmp / "bad.json"
        p.write_text(json.dumps({"feature": "f", "hypothesis": "h", "event": "e",
                                 "variants": [{"weight": 50}]}))
        code, out = self.fsx("create", "--plan", str(p))
        self.assertNotEqual(code, 0)
        self.assertIn("key", out["error"])


class TestVerdictEngine(unittest.TestCase):
    def test_ship_variant(self) -> None:
        v = fsx.verdict(RESULTS, 7, {"control": 50, "three_field": 50})
        self.assertEqual((v["verdict"], v["ship"]), ("SHIP_VARIANT", "three_field"))

    def test_srm_stops_everything(self) -> None:
        bad = json.loads(json.dumps(RESULTS)); bad["srm_p_value"] = 0.0001
        self.assertEqual(fsx.verdict(bad, 7, {})["verdict"], "STOP_SRM")

    def test_local_srm_when_flagsmith_has_none(self) -> None:
        bad = json.loads(json.dumps(RESULTS)); bad["srm_p_value"] = None
        bad["metrics"][0]["variants"]["control"]["n"] = 300  # 300 vs 790 on a 50/50 plan
        self.assertEqual(fsx.verdict(bad, 7, {"control": 50, "three_field": 50})["verdict"], "STOP_SRM")

    def test_small_sample_keeps_running(self) -> None:
        small = json.loads(json.dumps(RESULTS)); small["metrics"][0]["variants"]["control"]["n"] = 40
        small["srm_p_value"] = None
        self.assertEqual(fsx.verdict(small, 7, {})["verdict"], "KEEP_RUNNING")

    def test_high_p_win_but_ci_crosses_zero_keeps_running(self) -> None:
        r = json.loads(json.dumps(RESULTS))
        r["metrics"][0]["inference"]["three_field"].update(chance_to_win=0.96, ci_low=-0.02)
        self.assertEqual(fsx.verdict(r, 7, {})["verdict"], "KEEP_RUNNING")

    def test_credibly_worse_ships_control(self) -> None:
        r = json.loads(json.dumps(RESULTS))
        r["metrics"][0]["inference"]["three_field"].update(chance_to_win=0.01, ci_low=-0.4, ci_high=-0.1, lift=-0.25)
        self.assertEqual(fsx.verdict(r, 7, {})["verdict"], "SHIP_CONTROL")

    def test_srm_p_value_is_sane(self) -> None:
        self.assertGreater(fsx.srm_chi2_p([500, 510], [50, 50]), 0.5)
        self.assertLess(fsx.srm_chi2_p([300, 700], [50, 50]), 1e-10)


class TestSkillSpec(unittest.TestCase):
    def test_frontmatter_follows_agent_skills_spec(self) -> None:
        import re
        skill = FSX.parents[1]
        text = (skill / "SKILL.md").read_text("utf-8")
        fm = text.split("---")[1]
        name = re.search(r"^name: (.+)$", fm, re.M).group(1).strip()
        desc = re.search(r"^description: (.+)$", fm, re.M).group(1).strip()
        self.assertRegex(name, r"^[a-z0-9]+(-[a-z0-9]+)*$")
        self.assertLessEqual(len(name), 64)
        self.assertEqual(name, skill.name)
        self.assertLessEqual(len(desc), 1024)
        self.assertLess(text.count("\n"), 500)
        for ref in re.findall(r"\]\(((?:references|assets|scripts)/[^)]+)\)", text):
            self.assertTrue((skill / ref).exists(), ref)


if __name__ == "__main__":
    unittest.main()
