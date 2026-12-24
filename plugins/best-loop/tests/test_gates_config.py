"""設定で決まるゲートの小さな部品のテスト（ファイルの照合、成績のしきい値）。"""

import json
import tempfile
import unittest
from pathlib import Path

from loop.common import match_any
from loop.gates import check_thresholds, score_thresholds


class TestMatchAny(unittest.TestCase):
    def test_directory_pattern_covers_subtree(self):
        self.assertTrue(match_any("bench/ref/a/b.h", ["bench/ref/"]))
        self.assertFalse(match_any("bench/refx/b.h", ["bench/ref/"]))

    def test_star_crosses_slash(self):
        self.assertTrue(match_any("src/x/y.py", ["src/*.py"]))
        self.assertFalse(match_any("src/x/y.cpp", ["src/*.py"]))

    def test_builtin_frozen_style(self):
        self.assertTrue(match_any(".best-loop/config.json", [".best-loop/*"]))


class TestThresholds(unittest.TestCase):
    def test_min_max_equals(self):
        data = {"speedup": 1.2, "p99": 900, "match": True}
        self.assertEqual(
            check_thresholds(data, {"speedup": {"min": 1.0}, "p99": {"max": 1000}}), []
        )
        self.assertEqual(len(check_thresholds(data, {"speedup": {"min": 1.5}})), 1)
        self.assertEqual(len(check_thresholds(data, {"p99": {"max": 800}})), 1)
        self.assertEqual(check_thresholds(data, {"match": True}), [])
        self.assertEqual(len(check_thresholds({"match": False}, {"match": True})), 1)

    def test_missing_key_fails(self):
        self.assertEqual(len(check_thresholds({}, {"speedup": {"min": 1.0}})), 1)

    def test_non_number_does_not_pass_min(self):
        self.assertEqual(len(check_thresholds({"speedup": None}, {"speedup": {"min": 1.0}})), 1)

    def test_spec_target_overrides_config(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "score-target.json").write_text(json.dumps({"speedup": {"min": 2.0}}))
            th = score_thresholds(
                {"score": {"thresholds": {"speedup": {"min": 1.0}, "match": True}}}, Path(d)
            )
        self.assertEqual(th, {"speedup": {"min": 2.0}, "match": True})


if __name__ == "__main__":
    unittest.main()
