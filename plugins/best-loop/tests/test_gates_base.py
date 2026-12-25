"""best-loop gates --base（仕様なしで CI から回すとき）のテスト。"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GATES = Path(__file__).resolve().parent.parent / "loop" / "gates.py"


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


class TestBase(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp(prefix="bl-gates-"))
        _git(self.repo, "init", "-q")
        _git(self.repo, "config", "user.email", "t@example.invalid")
        _git(self.repo, "config", "user.name", "t")
        (self.repo / ".best-loop").mkdir()
        config = {
            "gates": [
                {
                    "name": "changed-is-a",
                    "run": 'test "{changed:*.py}" = "a.py" && test -n "$BEST_LOOP_BASE"',
                }
            ]
        }
        (self.repo / ".best-loop" / "config.json").write_text(json.dumps(config))
        (self.repo / "b.txt").write_text("x\n")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-qm", "base")
        (self.repo / "a.py").write_text("x = 1\n")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-qm", "change")

    def _run(self, *args):
        env = dict(os.environ, BEST_LOOP_PROJECT=str(self.repo))
        return subprocess.run(
            [sys.executable, str(GATES), *args],
            cwd=self.repo,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_base_selects_files_changed_since_base(self):
        proc = self._run("--base", "HEAD~1")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("[OK  ] changed-is-a", proc.stdout)

    def test_without_base_committed_changes_are_not_seen(self):
        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("省略", proc.stdout)


if __name__ == "__main__":
    unittest.main()
