"""PreToolUse hook の判定（loop/guard.py）のテスト。

自己承認の禁止と frozen の保護はループの安全網なので、取りこぼし・誤検出の両方を確かめる。
"""

import unittest
from unittest import mock

from loop import guard

FROZEN = [".best-loop/*", ".claude/settings.json", "bench/ref/"]


class TestApproveIsAlwaysDenied(unittest.TestCase):
    def test_direct_and_indirect_calls(self):
        for cmd in (
            "best-loop approve specs/001",
            "./plugins/best-loop/bin/best-loop approve specs/001",
            "python3 plugins/best-loop/loop/approve.py specs/001",
            "python3 loop/cli.py approve specs/001",
            "python3 -m loop.approve specs/001",
            "cd x && BEST_LOOP approve",
        ):
            with self.subTest(cmd=cmd):
                self.assertNotEqual(guard.check_bash_command(cmd), "")

    def test_other_commands_are_allowed(self):
        for cmd in ("best-loop gates", "git log --oneline", "echo approve-later", ""):
            with self.subTest(cmd=cmd):
                self.assertEqual(guard.check_bash_command(cmd), "")


class TestFrozenDuringLoop(unittest.TestCase):
    def setUp(self):
        patches = [
            mock.patch.object(guard, "_loop_active", return_value=True),
            mock.patch.object(guard, "frozen_patterns", return_value=FROZEN),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_edit_of_frozen_path_is_denied(self):
        for path in (".best-loop/config.json", "bench/ref/a.cpp", ".claude/settings.json"):
            with self.subTest(path=path):
                self.assertNotEqual(guard.check_edit_path(path), "")

    def test_edit_of_other_path_is_allowed(self):
        self.assertEqual(guard.check_edit_path("bench/cand/a.cpp"), "")

    def test_checkout_of_frozen_path_is_denied(self):
        self.assertNotEqual(guard.check_bash_command("git checkout -- bench/ref/a.cpp"), "")
        self.assertNotEqual(guard.check_bash_command("git restore .best-loop/config.json"), "")

    def test_checkout_of_other_path_is_allowed(self):
        self.assertEqual(guard.check_bash_command("git checkout -- bench/cand/a.cpp"), "")


class TestRecordsDuringLoop(unittest.TestCase):
    """判定役と人が書く記録（learned-checks / rebuilds / waivers）はエージェントに書き換えさせない。"""

    def setUp(self):
        p = mock.patch.object(guard, "_loop_active", return_value=True)
        p.start()
        self.addCleanup(p.stop)

    def test_edit_of_records_is_denied(self):
        for name in ("learned-checks.json", "rebuilds.json", "waivers.json"):
            with self.subTest(name=name):
                self.assertNotEqual(guard.check_edit_path(f".loop/001-x/{name}"), "")

    def test_shell_writes_to_records_are_denied(self):
        for cmd in (
            "echo [] > .loop/001-x/learned-checks.json",
            "rm .loop/001-x/learned-checks.json",
            "sed -i 's/a/b/' .loop/001-x/rebuilds.json",
            "python3 -c \"open('.loop/001-x/waivers.json','w')\"",
        ):
            with self.subTest(cmd=cmd):
                self.assertNotEqual(guard.check_bash_command(cmd), "")

    def test_reading_records_is_allowed(self):
        self.assertEqual(guard.check_bash_command("cat .loop/001-x/learned-checks.json"), "")
        self.assertEqual(guard.check_edit_path(".loop/001-x/round-1/responses.json"), "")


class TestOutsideLoop(unittest.TestCase):
    def test_frozen_paths_are_editable_when_no_loop_runs(self):
        with (
            mock.patch.object(guard, "_loop_active", return_value=False),
            mock.patch.object(guard, "frozen_patterns", return_value=FROZEN),
        ):
            self.assertEqual(guard.check_edit_path(".best-loop/config.json"), "")
            self.assertEqual(guard.check_bash_command("git checkout -- bench/ref/a.cpp"), "")


if __name__ == "__main__":
    unittest.main()
