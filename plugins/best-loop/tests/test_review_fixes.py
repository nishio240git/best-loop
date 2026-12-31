"""2026-12-31 の敵対的レビュー（PR #1〜#6 をそれぞれ別の検証役で）で見つかった重大な指摘の回帰テスト。"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loop import guard, review_judge
from loop.common import LoopPolicy
from loop.review_judge import Finding, classify

PLUGIN = Path(__file__).resolve().parent.parent
BL = PLUGIN / "bin" / "best-loop"
TASKS = "# Tasks\n\n## Phase 1: 実装\n\n- [ ] T001 書く\n"


def _git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


class Repo(unittest.TestCase):
    config: dict = {"gates": []}

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp(prefix="bl-fix-"))
        _git(self.repo, "init", "-q", "-b", "main")
        _git(self.repo, "config", "user.email", "t@example.invalid")
        _git(self.repo, "config", "user.name", "t")
        (self.repo / ".best-loop").mkdir()
        (self.repo / ".best-loop" / "config.json").write_text(json.dumps(self.config))
        (self.repo / ".gitignore").write_text(".loop/\nlogs/\n__pycache__/\n")
        spec = self.repo / "specs" / "001-demo"
        spec.mkdir(parents=True)
        for name in ("spec.md", "plan.md"):
            (spec / name).write_text("# x\n")
        (spec / "tasks.md").write_text(TASKS)
        self.extra_files()
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-qm", "init")
        self.env = dict(os.environ, BEST_LOOP_PROJECT=str(self.repo))
        for k in ("LOOP_DIRTY_START", "LOOP_CREATE_PR", "LOOP_PLUGIN", "LOOP_CLAUDE_ARGS"):
            self.env.pop(k, None)

    def extra_files(self):
        pass

    def bl(self, *args, **env):
        return subprocess.run(
            [str(BL), *args],
            cwd=self.repo,
            env=dict(self.env, **env),
            capture_output=True,
            text=True,
            check=False,
        )

    def approve(self):
        proc = self.bl("approve", "specs/001-demo", "--yes")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class TestPinnedBase(Repo):
    """PR #2・#3: 実行中に approval.json ごとコミットすると、承認の起点が動いて確認がすり抜けた。"""

    def test_commit_that_moves_approval_is_caught(self):
        self.approve()
        self.assertEqual(self.bl("ctl", "start", "specs/001-demo").returncode, 0)
        spec = self.repo / "specs" / "001-demo"
        (spec / "spec.md").write_text("# 書き換えた仕様\n")
        data = json.loads((spec / "approval.json").read_text())
        data["known_failures"] = ["x"]
        (spec / "approval.json").write_text(json.dumps(data))
        _git(self.repo, "commit", "-qam", "エージェントのコミット")
        proc = self.bl("gates")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("承認の起点が開始後に変わっています", proc.stderr)


class TestSkippedTests(Repo):
    """PR #2・#3: @unittest.skip を足すだけでテストのゲートが通っていた。"""

    config = {"gates": [{"name": "tests", "type": "unittest", "dirs": ["tests"]}]}

    def extra_files(self):
        (self.repo / "tests").mkdir()
        (self.repo / "tests" / "__init__.py").write_text("")
        (self.repo / "tests" / "test_a.py").write_text(
            "import unittest\n\n\nclass T(unittest.TestCase):\n"
            "    def test_one(self):\n        self.assertTrue(True)\n"
        )

    def test_new_skip_fails_the_gate(self):
        self.approve()
        self.bl("ctl", "start", "specs/001-demo")
        self.assertEqual(self.bl("gates").returncode, 0)
        path = self.repo / "tests" / "test_a.py"
        path.write_text(
            path.read_text().replace(
                "    def test_one", "    @unittest.skip('x')\n    def test_one"
            )
        )
        proc = self.bl("gates")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("飛ばされた", proc.stderr)

    def test_missing_test_dir_fails(self):
        self.approve()
        self.bl("ctl", "start", "specs/001-demo")
        cfg = {"gates": [{"name": "tests", "type": "unittest", "dirs": ["no_such_dir"]}]}
        (self.repo / ".best-loop" / "config.json").write_text(json.dumps(cfg))
        proc = self.bl("gates")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("ディレクトリがありません", proc.stderr)


class TestScopePaths(Repo):
    """PR #5・#6: リネームと日本語のファイル名で、差分と作り直しがずれていた。"""

    def extra_files(self):
        (self.repo / "old.py").write_text("old\n")
        (self.repo / "日本語.py").write_text("a\n")

    def test_rename_by_other_spec_is_excluded_and_kept(self):
        self.approve()
        _git(self.repo, "mv", "old.py", "new.py")
        self.bl("ctl", "start", "specs/001-demo", LOOP_DIRTY_START="exclude")
        self.assertEqual(self.bl("ctl", "prepare-round", "1").returncode, 0)
        rd = self.repo / ".loop" / "001-demo" / "round-1"
        self.assertEqual((rd / "diff.patch").read_text(), "")
        (self.repo / "b.py").write_text("b\n")
        proc = self.bl("ctl", "rebuild", "--round", "1")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse((self.repo / "old.py").exists())  # 別の仕様のリネームを戻さない
        self.assertTrue((self.repo / "new.py").exists())
        self.assertFalse((self.repo / "b.py").exists())

    def test_non_ascii_paths_are_reviewed_and_rebuilt(self):
        self.approve()
        self.bl("ctl", "start", "specs/001-demo")
        (self.repo / "日本語.py").write_text("a\nb\n")
        (self.repo / "新規 ファイル.py").write_text("n\n")
        self.bl("ctl", "prepare-round", "1")
        rd = self.repo / ".loop" / "001-demo" / "round-1"
        files = (rd / "changed-files.txt").read_text().splitlines()
        self.assertEqual(sorted(files), ["新規 ファイル.py", "日本語.py"])
        self.assertIn("+n", (rd / "diff.patch").read_text())
        self.assertEqual(self.bl("ctl", "rebuild", "--round", "1").returncode, 0)
        self.assertEqual((self.repo / "日本語.py").read_text(), "a\n")
        self.assertFalse((self.repo / "新規 ファイル.py").exists())


class TestCreatePrOnDefaultBranch(Repo):
    """PR #2: LOOP_CREATE_PR=1 が main に直接コミット・push していた。"""

    def test_refuses_on_main(self):
        self.approve()
        fake = self.repo / "fake.sh"
        fake.write_text("#!/bin/sh\necho '[]'\n")
        fake.chmod(0o755)
        before = _git(self.repo, "rev-list", "--count", "HEAD")
        proc = self.bl(
            "run",
            "specs/001-demo",
            "--review",
            CLAUDE_BIN=str(fake),
            LOOP_NO_REVIEW="1",
            LOOP_CREATE_PR="1",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("既定ブランチ", proc.stdout)
        self.assertEqual(_git(self.repo, "rev-list", "--count", "HEAD"), before)


class TestHistoryAfterRebuild(Repo):
    """PR #5: 作り直す前のラウンドの数を引きずり、作り直したあとの最初の指摘で即 ESCALATE になっていた。"""

    def test_new_finding_after_rebuild_is_fixable(self):
        fdir = self.repo / ".loop" / "001-demo"
        for n in (1, 2, 3):
            (fdir / f"round-{n}").mkdir(parents=True)
            blocking = [{"key": f"R{n}-spec-1", "file": "a.py", "title": "古い指摘", "streak": n}]
            (fdir / f"round-{n}" / "verdict.json").write_text(json.dumps({"blocking": blocking}))
        (fdir / "rebuilds.json").write_text(json.dumps([{"round": 3}]))
        rd = fdir / "round-4"
        rd.mkdir()
        (rd / "changed-files.txt").write_text("b.py\n")
        finding = {
            "severity": "major",
            "file": "b.py",
            "title": "まったく新しい欠陥",
            "evidence": "x",
        }
        (rd / "spec.json").write_text(json.dumps({"findings": [finding]}))
        proc = self.bl(
            "judge",
            "--feature",
            "001-demo",
            "--round",
            "4",
            "--perspectives",
            "spec",
            "--max-rounds",
            "3",
        )
        self.assertEqual(proc.returncode, 10, proc.stdout + proc.stderr)  # FIX


class TestWaiverIsExact(unittest.TestCase):
    """PR #2: 人の受け入れ（waiver）がタイトルの近い別の重大指摘まで受け入れていた。"""

    def test_similar_title_is_not_waived(self):
        f = Finding("safety", "major", "a.py", 1, "target に NaN を渡すと出力が NaN のまま", "x")
        fs = classify(
            [f], {"a.py"}, [{"file": "a.py", "title": "initial に NaN を渡すと出力が NaN のまま"}]
        )
        self.assertTrue(fs[0].blocking)

    def test_same_title_or_key_is_waived(self):
        f = Finding("safety", "major", "a.py", 1, "NaN が出る", "x", key="R1-safety-1")
        self.assertFalse(classify([f], {"a.py"}, [{"key": "R1-safety-1"}])[0].blocking)


class TestPromoteChecks(unittest.TestCase):
    """PR #5: 壊れた check や書き換える check が機械チェックに昇格していた。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bl-promote-"))
        p = mock.patch.object(review_judge, "feature_dir", return_value=self.tmp)
        p.start()
        self.addCleanup(p.stop)

    def finding(self, check):
        f = Finding("maintainability", "major", "a.py", 1, "重複", "x", key="R2-m-1", check=check)
        f.streak = 2
        return f

    def test_unsafe_and_broken_checks_are_not_promoted(self):
        for cmd in ("rm -rf src", "echo x > a.py", "grep x .loop/f/rebuilds.json", "curl http://x"):
            with self.subTest(cmd=cmd):
                f = self.finding(cmd)
                self.assertEqual(review_judge.promote_checks("f", 2, [f], LoopPolicy()), [])
                self.assertIn("使えない", " ".join(f.notes))
        for rc in (2, 126, 127, 130):
            with (
                self.subTest(rc=rc),
                mock.patch.object(review_judge, "run_check", return_value=(rc, "")),
            ):
                f = self.finding("test 1 -eq 0")
                self.assertEqual(review_judge.promote_checks("f", 2, [f], LoopPolicy()), [])
                self.assertIn("壊れている", " ".join(f.notes))

    def test_a_failing_read_only_check_is_promoted(self):
        with mock.patch.object(review_judge, "run_check", return_value=(1, "")):
            added = review_judge.promote_checks(
                "f", 2, [self.finding("test 3 -le 1")], LoopPolicy()
            )
        self.assertEqual(len(added), 1)


class TestGuardHardening(unittest.TestCase):
    """PR #3・#5: guard が jq なしで黙って許可し、ディレクトリ指定や一括巻き戻しを見逃していた。"""

    def setUp(self):
        for p in (
            mock.patch.object(guard, "_loop_active", return_value=True),
            mock.patch.object(guard, "frozen_patterns", return_value=[".best-loop/*", "ref/"]),
        ):
            p.start()
            self.addCleanup(p.stop)

    def test_denied_during_loop(self):
        for cmd in (
            "git checkout -- ref",
            "git checkout HEAD -- .best-loop",
            "git checkout .",
            "git restore .",
            "git reset --hard",
            "git stash",
            "git clean -fd",
            "rm -rf .loop/001-x",
            "find .loop -name learned-checks.json -delete",
            "echo {} > specs/001-x/approval.json",
        ):
            with self.subTest(cmd=cmd):
                self.assertNotEqual(guard.check_bash_command(cmd), "")
        self.assertNotEqual(guard.check_edit_path("specs/001-x/approval.json"), "")

    def test_reads_are_allowed(self):
        for cmd in (
            "cat .loop/001-x/learned-checks.json 2>/dev/null",
            "git checkout -- src/a.py",
            "python3 -m unittest 2>&1 | tail",
            "cat restart.json > out.txt",
        ):
            with self.subTest(cmd=cmd):
                self.assertEqual(guard.check_bash_command(cmd), "")

    def test_hook_mode_reads_json_and_fails_closed(self):
        out = guard.hook(json.dumps({"tool_name": "Bash", "tool_input": {"command": "git stash"}}))
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(guard.hook(json.dumps({"tool_name": "Read", "tool_input": {}})), "")
        self.assertIn("deny", guard.hook("not json"))

    def test_guard_sh_works_without_jq(self):
        env = dict(os.environ, PATH="/usr/bin:/bin")
        inp = json.dumps(
            {"tool_name": "Bash", "tool_input": {"command": "best-loop approve specs/x"}}
        )
        proc = subprocess.run(
            ["bash", str(PLUGIN / "hooks" / "guard.sh")],
            input=inp,
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self.assertIn('"deny"', proc.stdout, proc.stderr)


if __name__ == "__main__":
    unittest.main()
