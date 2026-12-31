"""run.sh の通しテスト（偽の claude）: 同じ指摘が直らないときの3つの手と、プラグインの自動読み込み。

実装役は最初、同じガードを3か所にコピペし、修理を頼まれても直さない（004 と同じ形）。
作り直しを頼まれたときだけ、共通化した形で書く。
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
BL = PLUGIN / "bin" / "best-loop"
FAKE = Path(__file__).resolve().parent / "fixtures" / "fake_claude.py"

TASKS = """# Tasks

## Phase 1: 実装

- [ ] T001 demo.py に clean() を書く
"""


def _git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


class RunRepeatBase(unittest.TestCase):
    scenario = "with-check"

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp(prefix="bl-run-"))
        _git(self.repo, "init", "-q")
        _git(self.repo, "config", "user.email", "t@example.invalid")
        _git(self.repo, "config", "user.name", "t")
        (self.repo / ".best-loop").mkdir()
        config = {
            "gates": [{"name": "import", "run": "python3 -c 'import demo'"}],
            "review": {"perspectives": ["maintainability", "spec"], "max_rounds": 3},
        }
        (self.repo / ".best-loop" / "config.json").write_text(json.dumps(config))
        (self.repo / ".gitignore").write_text(".loop/\nlogs/\n__pycache__/\n")
        spec = self.repo / "specs" / "001-demo"
        spec.mkdir(parents=True)
        (spec / "spec.md").write_text("# demo\n")
        (spec / "plan.md").write_text("# plan\n")
        (spec / "tasks.md").write_text(TASKS)
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-qm", "spec")
        self.env = dict(
            os.environ,
            BEST_LOOP_PROJECT=str(self.repo),
            CLAUDE_BIN=str(FAKE),
            FAKE_LOG=str(self.repo / "fake.log"),
            FAKE_SCENARIO=self.scenario,
        )
        for k in ("LOOP_PLUGIN", "LOOP_CLAUDE_ARGS", "LOOP_NO_REVIEW", "LOOP_MAX_REBUILDS"):
            self.env.pop(k, None)
        proc = self.bl("approve", "specs/001-demo", "--yes")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        # ループの前からある、作業と関係のない未追跡ファイル（作り直しで消してはいけない）
        (self.repo / "notes.txt").write_text("keep me\n")
        (self.repo / "fake.log").write_text("")

    def bl(self, *args, **env):
        return subprocess.run(
            [str(BL), *args],
            cwd=self.repo,
            env=dict(self.env, **env),
            capture_output=True,
            text=True,
            check=False,
            timeout=300,
        )

    def fdir(self):
        return self.repo / ".loop" / "001-demo"

    def verdict(self, n):
        return json.loads((self.fdir() / f"round-{n}" / "verdict.json").read_text())

    def calls(self):
        return [json.loads(x) for x in (self.repo / "fake.log").read_text().splitlines() if x]


class TestWithCheck(RunRepeatBase):
    """check つきの指摘: 2ラウンド目で機械チェックに昇格 → 修理のあとゲートが落ちる → 作り直し → PASS。"""

    def test_promote_then_rebuild_then_pass(self):
        proc = self.bl("run", "specs/001-demo")
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)

        self.assertEqual(self.verdict(1)["decision"], "FIX")
        v2 = self.verdict(2)
        self.assertEqual(v2["decision"], "FIX")
        # タイトルが違っても repeats で同じ指摘と分かる
        self.assertEqual(v2["blocking"][0]["streak"], 2)
        self.assertEqual(v2["promoted_checks"], ["learned-R2-maintainability-1"])
        learned = json.loads((self.fdir() / "learned-checks.json").read_text())
        self.assertEqual(learned[0]["from"], "R2-maintainability-1")
        # 実装役には場所と直し方つきで渡る
        handoff = (self.fdir() / "round-2" / "to-fix.md").read_text()
        self.assertIn("`demo.py:2-4`", handoff)
        self.assertIn("_finite(x)", handoff)
        self.assertIn("2 ラウンド続いている", handoff)

        # 修理のあと学んだチェックが落ちたので作り直した
        rebuilds = json.loads((self.fdir() / "rebuilds.json").read_text())
        self.assertEqual(len(rebuilds), 1)
        self.assertEqual(rebuilds[0]["round"], 2)
        saved = self.fdir() / "attempts" / "attempt-1" / "untracked" / "demo.py"
        self.assertEqual(saved.read_text().count("if "), 3)  # 前の試みは残る
        self.assertEqual((self.repo / "notes.txt").read_text(), "keep me\n")  # 関係ないものは残る

        self.assertEqual(self.verdict(3)["decision"], "PASS")
        self.assertIn("_finite", (self.repo / "demo.py").read_text())
        body = (self.fdir() / "pr-body.md").read_text()
        self.assertIn("## 作り直し", body)
        usage = json.loads(self.bl("ctl", "usage", "001-demo").stdout)
        self.assertEqual((usage["decision"], usage["rounds"], usage["rebuilds"]), ("PASS", 3, 1))
        self.assertEqual(usage["roles"]["review"]["calls"], 6)
        self.assertIn("learned-R2-maintainability-1", body)

    def test_plugin_dir_is_added_when_not_installed(self):
        proc = self.bl("run", "specs/001-demo")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        runs = [c for c in self.calls() if "-p" in c]
        self.assertTrue(runs)
        for c in runs:
            self.assertIn("--plugin-dir", c, c)
            self.assertEqual(c[c.index("--plugin-dir") + 1], str(PLUGIN))

    def test_installed_plugin_is_used_as_is(self):
        installed = json.dumps(
            [{"id": "best-loop@best-loop", "enabled": True, "installPath": "/x"}]
        )
        proc = self.bl("run", "specs/001-demo", FAKE_PLUGINS=installed)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse([c for c in self.calls() if "--plugin-dir" in c])
        self.assertIn("場所が違う", (self.fdir() / "run.log").read_text())

    def test_no_review_passes_on_gates_alone(self):
        proc = self.bl("run", "specs/001-demo", LOOP_NO_REVIEW="1")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse([c for c in self.calls() if "--agent" in c])
        self.assertFalse(list(self.fdir().glob("round-*")))
        self.assertIn("レビュー: なし", (self.fdir() / "pr-body.md").read_text())


class TestWithoutCheck(RunRepeatBase):
    """check のない指摘: 3ラウンド続いたら（修理2回で直らない）作り直し → PASS。"""

    scenario = "without-check"

    def test_rebuild_after_two_failed_fixes(self):
        proc = self.bl("run", "specs/001-demo")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(
            [self.verdict(n)["decision"] for n in (1, 2, 3, 4)], ["FIX", "FIX", "REBUILD", "PASS"]
        )
        self.assertFalse((self.fdir() / "learned-checks.json").exists())
        self.assertIn("check がないので", json.dumps(self.verdict(2), ensure_ascii=False))
        self.assertIn("作り直し", (self.fdir() / "round-3" / "rebuild.md").read_text())

    def test_old_behaviour_without_rebuilds(self):
        proc = self.bl("run", "specs/001-demo", LOOP_MAX_REBUILDS="0")
        self.assertEqual(proc.returncode, 20, proc.stdout + proc.stderr)
        self.assertEqual(self.verdict(3)["decision"], "ESCALATE")
        self.assertIn("詰まった", (self.fdir() / "escalation.md").read_text())
        self.assertFalse((self.fdir() / "rebuilds.json").exists())


if __name__ == "__main__":
    unittest.main()
