"""評価器（quality）の部品のテスト。"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from quality import complexity, mutation, testquality
from quality.diffinfo import changed_lines


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _repo(files: dict[str, str]) -> Path:
    root = Path(tempfile.mkdtemp(prefix="bl-test-"))
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "t")
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(textwrap.dedent(text), encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    return root


class TestStrength(unittest.TestCase):
    def _strengths(self, src: str) -> dict[str, str]:
        # Arrange
        repo = _repo({"test_x.py": src})
        # Act
        infos = testquality.analyze_python(repo, "test_x.py")
        # Assert
        return {t.name: t.strength for t in infos}

    def test_value_comparison_is_strong(self) -> None:
        got = self._strengths(
            """
            def test_a():
                assert f(1) == 2
            """
        )
        self.assertEqual(got, {"test_a": "strong"})

    def test_presence_checks_are_weak(self) -> None:
        got = self._strengths(
            """
            import unittest
            class T(unittest.TestCase):
                def test_none(self):
                    self.assertIsNotNone(f())
                def test_truthy(self):
                    assert f()
                def test_empty(self):
                    assert f() == []
            """
        )
        self.assertEqual(got, {"test_none": "weak", "test_truthy": "weak", "test_empty": "weak"})

    def test_always_true_and_missing_are_flagged(self) -> None:
        got = self._strengths(
            """
            def test_trivial():
                assert True
            def test_nothing():
                f()
            """
        )
        self.assertEqual(got, {"test_trivial": "trivial", "test_nothing": "none"})

    def test_assert_true_with_comparison_is_strong(self) -> None:
        got = self._strengths(
            """
            import unittest
            class T(unittest.TestCase):
                def test_cmp(self):
                    self.assertTrue(f() < 3)
            """
        )
        self.assertEqual(got, {"test_cmp": "strong"})


class TestAAA(unittest.TestCase):
    def test_marks_and_interleaving(self) -> None:
        # Arrange
        repo = _repo(
            {
                "test_y.py": """
                def test_marked():
                    # Arrange
                    x = 1
                    # Act
                    y = f(x)
                    # Assert
                    assert y == 2

                def test_mixed():
                    assert f(1) == 2
                    g()
                    assert f(2) == 3
                """
            }
        )
        # Act
        infos = {t.name: t for t in testquality.analyze_python(repo, "test_y.py")}
        # Assert
        self.assertTrue(infos["test_marked"].aaa_marked)
        self.assertFalse(infos["test_marked"].interleaved)
        self.assertFalse(infos["test_mixed"].aaa_marked)
        self.assertTrue(infos["test_mixed"].interleaved)


class TestGtest(unittest.TestCase):
    def test_macro_strength(self) -> None:
        # Arrange
        repo = _repo(
            {
                "t.cpp": """
                TEST(Leg, Ik) { EXPECT_NEAR(ik(1.0), 0.5, 1e-6); }
                TEST(Leg, NotNan) { EXPECT_TRUE(ok()); }
                TEST(Leg, Cmp) { EXPECT_TRUE(a() < b()); }
                TEST(Leg, Empty) { run(); }
                """
            }
        )
        # Act
        got = {t.name: t.strength for t in testquality.analyze_gtest(repo, "t.cpp")}
        # Assert
        self.assertEqual(
            got,
            {"Leg.Ik": "strong", "Leg.NotNan": "weak", "Leg.Cmp": "strong", "Leg.Empty": "none"},
        )


class TestChangedLines(unittest.TestCase):
    def test_modified_and_untracked_lines(self) -> None:
        # Arrange
        repo = _repo({"a.py": "x = 1\ny = 2\nz = 3\n"})
        (repo / "a.py").write_text("x = 1\ny = 20\nz = 3\nw = 4\n", encoding="utf-8")
        (repo / "b.py").write_text("q = 1\nr = 2\n", encoding="utf-8")
        # Act
        got = changed_lines(repo, "HEAD")
        # Assert
        self.assertEqual(got, {"a.py": {2, 4}, "b.py": {1, 2}})


class TestErosion(unittest.TestCase):
    def test_share_of_heavy_functions(self) -> None:
        # Arrange
        light = complexity.Function("a", "f", 1, 4, ccn=2, nloc=4)
        heavy = complexity.Function("a", "g", 5, 20, ccn=12, nloc=16)
        # Act
        e = complexity.erosion([light, heavy], tau=10)
        # Assert
        self.assertAlmostEqual(e, (12 * 4) / (2 * 2 + 12 * 4))

    def test_empty_is_zero(self) -> None:
        self.assertEqual(complexity.erosion([]), 0.0)


class TestMutation(unittest.TestCase):
    def test_boundary_mutant_survives_without_boundary_test(self) -> None:
        # Arrange（境界ちょうどを確かめないテスト）
        repo = _repo(
            {
                "m.py": "def over(x, limit):\n    return x > limit\n",
                "test_m.py": (
                    "import unittest\nfrom m import over\n"
                    "class T(unittest.TestCase):\n"
                    "    def test_far(self):\n"
                    "        self.assertTrue(over(10, 1))\n"
                    "        self.assertFalse(over(0, 1))\n"
                ),
            }
        )
        # Act
        result = mutation.run_mutation(
            repo,
            {"m.py": {2}},
            is_target=lambda rel: rel == "m.py",
            make=mutation.python_mutants,
            test_cmd=f"{sys.executable} -m unittest -q test_m",
        )
        # Assert
        kinds = {s["kind"] for s in result["survivors"]}
        self.assertIn("compare Gt", kinds)
        self.assertLess(result["mutation_score"], 1.0)

    def test_cpp_operator_mutants_skip_comments(self) -> None:
        # Arrange
        src = "int f(int a) {\n  // a < 1\n  return a < 1 ? 0 : a + 1;\n}\n"
        # Act
        got = mutation.cpp_mutants(src, {2, 3})
        # Assert
        self.assertEqual({(m[2], m[1]) for m in got}, {(3, "< -> <="), (3, "+ -> -")})


if __name__ == "__main__":
    unittest.main()
