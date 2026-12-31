"""レビューの範囲（loop/scope.py）のテスト: レビュー役に渡す差分は、この仕様の実行を始めてからの変更だけ。

12/29 の 004 では、別の仕様（002・003）の未コミットの変更がレビューに混ざった。開始時に承認時点から
変わったファイルがあれば既定では始めず、LOOP_DIRTY_START=exclude ならそれを除いてレビューする。
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

BL = Path(__file__).resolve().parent.parent / "bin" / "best-loop"
TASKS = "# Tasks\n\n## Phase 1: 実装\n\n- [ ] T001 b.py を書く\n"


def _git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


class ScopeBase(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp(prefix="bl-scope-"))
        _git(self.repo, "init", "-q")
        _git(self.repo, "config", "user.email", "t@example.invalid")
        _git(self.repo, "config", "user.name", "t")
        (self.repo / ".best-loop").mkdir()
        (self.repo / ".best-loop" / "config.json").write_text(json.dumps({"gates": []}))
        (self.repo / ".gitignore").write_text(".loop/\nlogs/\n")
        (self.repo / "a.py").write_text("x = 1\n")
        spec = self.repo / "specs" / "001-demo"
        spec.mkdir(parents=True)
        for name in ("spec.md", "plan.md"):
            (spec / name).write_text("# x\n")
        (spec / "tasks.md").write_text(TASKS)
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-qm", "init")
        self.env = dict(os.environ, BEST_LOOP_PROJECT=str(self.repo))
        self.env.pop("LOOP_DIRTY_START", None)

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
        return _git(self.repo, "rev-parse", "HEAD").strip()

    def other_task_work(self):
        """別の仕様の作業（未コミット）: a.py の変更と、新しい未追跡ファイル。"""
        (self.repo / "a.py").write_text("x = 1\ny = 2  # 別の仕様\n")
        (self.repo / "other.py").write_text("z = 3\n")

    def round1(self):
        proc = self.bl("ctl", "prepare-round", "1")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        rd = self.repo / ".loop" / "001-demo" / "round-1"
        files = (rd / "changed-files.txt").read_text().split()
        return files, (rd / "diff.patch").read_text()

    def snapshot(self):
        return json.loads((self.repo / ".loop" / "001-demo" / "start.json").read_text())


class TestCleanStart(ScopeBase):
    def test_clean_start_compares_from_approval(self):
        base = self.approve()
        proc = self.bl("ctl", "start", "specs/001-demo")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertEqual(self.snapshot()["start_commit"], base)
        (self.repo / "b.py").write_text("print('hi')\n")
        files, patch = self.round1()
        self.assertEqual(files, ["b.py"])
        self.assertIn("+print('hi')", patch)


class TestDirtyStart(ScopeBase):
    def test_default_stops_and_lists_the_files(self):
        self.approve()
        self.other_task_work()
        proc = self.bl("ctl", "start", "specs/001-demo")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("a.py", proc.stdout)
        self.assertIn("LOOP_DIRTY_START=exclude", proc.stdout)
        self.assertFalse((self.repo / ".loop" / "state.json").exists())

    def test_commit_after_approval_also_counts(self):
        self.approve()
        (self.repo / "a.py").write_text("x = 2\n")
        _git(self.repo, "commit", "-qam", "承認のあとのコミット")
        proc = self.bl("ctl", "start", "specs/001-demo")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("a.py", proc.stdout)

    def test_run_sh_stops_before_calling_claude(self):
        self.approve()
        self.other_task_work()
        log = self.repo / "fake.log"
        fake = self.repo / "fake-claude.sh"
        fake.write_text(f'#!/bin/sh\necho "$@" >> {log}\necho "[]"\n')
        fake.chmod(0o755)
        proc = self.bl("run", "specs/001-demo", CLAUDE_BIN=str(fake))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("開始できません", proc.stdout + proc.stderr)
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertFalse([c for c in calls if "-p" in c.split()], calls)

    def test_exclude_reviews_only_changes_since_start(self):
        self.approve()
        self.other_task_work()
        proc = self.bl("ctl", "start", "specs/001-demo", LOOP_DIRTY_START="exclude")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("除外", proc.stdout)
        self.assertEqual(self.snapshot()["dirty"], ["a.py"])
        # この仕様の実装: a.py に1行足し、b.py を作る
        (self.repo / "a.py").write_text("x = 1\ny = 2  # 別の仕様\nw = 4  # この仕様\n")
        (self.repo / "b.py").write_text("print('hi')\n")
        files, patch = self.round1()
        self.assertEqual(files, ["a.py", "b.py"])
        self.assertIn("+w = 4", patch)
        self.assertNotIn("+y = 2", patch)  # 別の仕様の変更は入らない
        self.assertNotIn("other.py", patch)

    def test_exclude_without_further_change_reviews_nothing_of_it(self):
        self.approve()
        self.other_task_work()
        self.bl("ctl", "start", "specs/001-demo", LOOP_DIRTY_START="exclude")
        files, patch = self.round1()
        self.assertEqual(files, [])
        self.assertEqual(patch, "")

    def test_rebuild_restores_the_start_state_not_the_approval(self):
        self.approve()
        self.other_task_work()
        self.bl("ctl", "start", "specs/001-demo", LOOP_DIRTY_START="exclude")
        (self.repo / "a.py").write_text("x = 1\ny = 2  # 別の仕様\nw = 4  # この仕様\n")
        (self.repo / "b.py").write_text("print('hi')\n")
        (self.repo / ".loop" / "001-demo" / "round-1").mkdir(parents=True)
        proc = self.bl("ctl", "rebuild", "--round", "1")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual((self.repo / "a.py").read_text(), "x = 1\ny = 2  # 別の仕様\n")
        self.assertFalse((self.repo / "b.py").exists())
        self.assertTrue((self.repo / "other.py").exists())
        self.assertEqual(_git(self.repo, "diff", "--cached", "--name-only"), "")  # index は触らない

    def test_resume_keeps_the_start_snapshot(self):
        self.approve()
        self.other_task_work()
        self.bl("ctl", "start", "specs/001-demo", LOOP_DIRTY_START="exclude")
        self.bl("ctl", "stop")
        (self.repo / "b.py").write_text("print('hi')\n")  # 前回の実行の変更
        proc = self.bl("ctl", "start", "specs/001-demo", "--resume")  # stop の既定でも止まらない
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        files, patch = self.round1()
        self.assertEqual(files, ["b.py"])
        self.assertNotIn("+y = 2", patch)

    def test_unknown_mode_is_refused(self):
        self.approve()
        proc = self.bl("ctl", "start", "specs/001-demo", LOOP_DIRTY_START="ignore")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("stop / exclude", proc.stdout)


if __name__ == "__main__":
    unittest.main()
