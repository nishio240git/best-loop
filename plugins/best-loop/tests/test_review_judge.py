"""判定役（止まる条件）のテスト。ここが崩れるとループが終わらなくなるので厚めに見る。"""

import unittest

from loop.common import find_phase, normalize_checkboxes, parse_phases
from loop.review_judge import ESCALATE, FIX, PASS, REBUILD, Finding, classify, judge, same_issue

CHANGED = {"loopdemo/rate_limit.py", "tests/test_rate_limit.py"}


def f(
    sev="major",
    file="loopdemo/rate_limit.py",
    title="NaN 入力で NaN が出る",
    ev="update(nan)",
    p="safety",
):
    return Finding(perspective=p, severity=sev, file=file, line=10, title=title, evidence=ev)


def run(fs, prev=None, responses=(), history=(), round_no=1, max_rounds=3, errors=(), **kw):
    fs = classify(fs, CHANGED)
    return judge(
        round_no, fs, list(errors), prev, list(responses), list(history), max_rounds, **kw
    ), fs


class TestClassify(unittest.TestCase):
    def test_no_evidence_is_downgraded(self):
        (decision, _), fs = run([f(ev="")])
        self.assertEqual(decision, PASS)
        self.assertEqual(fs[0].severity, "minor")
        self.assertEqual(fs[0].status, "downgraded")

    def test_out_of_scope_does_not_loop(self):
        (decision, _), fs = run([f(file="loopdemo/control.py")])
        self.assertEqual(decision, PASS)
        self.assertEqual(fs[0].status, "out_of_scope")

    def test_minor_and_nit_do_not_loop(self):
        (decision, _), _ = run([f(sev="minor"), f(sev="nit", title="名前")])
        self.assertEqual(decision, PASS)

    def test_duplicates_across_perspectives_are_merged(self):
        fs = classify(
            [f(p="safety", sev="major"), f(p="spec", sev="blocker", title="NaN 入力で NaN を出力")],
            CHANGED,
        )
        self.assertEqual(len(fs), 1)
        self.assertEqual(fs[0].severity, "blocker")
        self.assertEqual(fs[0].also_from, ["spec"])

    def test_waiver_removes_finding(self):
        fs = classify(
            [f()], CHANGED, [{"file": "loopdemo/rate_limit.py", "title": "NaN 入力で NaN が出る"}]
        )
        self.assertEqual(fs[0].status, "waived")
        self.assertFalse(fs[0].blocking)


class TestJudge(unittest.TestCase):
    def test_blocking_goes_back_to_implementer(self):
        (decision, _), _ = run([f()])
        self.assertEqual(decision, FIX)

    def test_unreadable_review_escalates(self):
        (decision, reasons), _ = run([], errors=["safety: 読めない"])
        self.assertEqual(decision, ESCALATE)
        self.assertIn("安全側", reasons[0])

    def test_max_rounds_escalates(self):
        (decision, reasons), _ = run([f()], round_no=3, history=[3, 1])
        self.assertEqual(decision, ESCALATE)
        self.assertIn("上限", reasons[0])

    def test_disputed_then_resubmitted_escalates(self):
        prev = {
            "blocking": [
                {
                    "key": "R1-safety-1",
                    "file": "loopdemo/rate_limit.py",
                    "title": "NaN 入力で NaN が出る",
                    "streak": 1,
                }
            ]
        }
        responses = [{"finding": "R1-safety-1", "action": "disputed", "reason": "仕様外"}]
        (decision, reasons), _ = run(
            [f(title="NaN 入力時に NaN が出力される")], prev, responses, [1], round_no=2
        )
        self.assertEqual(decision, ESCALATE)
        self.assertIn("割れた", reasons[0])

    def test_fixed_but_still_there_counts_streak(self):
        prev = {
            "blocking": [
                {
                    "key": "R2-safety-1",
                    "file": "loopdemo/rate_limit.py",
                    "title": "NaN 入力で NaN が出る",
                    "streak": 2,
                }
            ]
        }
        responses = [{"finding": "R2-safety-1", "action": "fixed"}]
        (decision, reasons), fs = run([f()], prev, responses, [1, 1], round_no=3, max_rounds=5)
        self.assertEqual(decision, ESCALATE)
        self.assertEqual(fs[0].streak, 3)
        self.assertIn("詰まった", reasons[0])

    def test_not_decreasing_escalates_before_cap(self):
        (decision, reasons), _ = run(
            [f(title="a 問題"), f(title="b 別の欠陥", file="tests/test_rate_limit.py")],
            history=[1, 2],
            round_no=3,
            max_rounds=5,
        )
        self.assertEqual(decision, ESCALATE)
        self.assertIn("減らない", reasons[0])

    def test_zero_before_is_not_counted_as_not_decreasing(self):
        # PASS（0件）のあとにレビューをやり直して重大が出ても、「減らない」とはみなさない
        (decision, _), _ = run([f()], history=[0, 1], round_no=3, max_rounds=5)
        self.assertEqual(decision, FIX)

    def test_new_issue_in_later_round_is_fixable(self):
        prev = {
            "blocking": [
                {
                    "key": "R1-safety-1",
                    "file": "loopdemo/rate_limit.py",
                    "title": "NaN 入力で NaN が出る",
                    "streak": 1,
                }
            ]
        }
        (decision, _), fs = run([f(title="dt がゼロで割り算")], prev, [], [1], round_no=2)
        self.assertEqual(decision, FIX)
        self.assertEqual(fs[0].streak, 1)


class TestSameIssue(unittest.TestCase):
    def test_different_file_is_different(self):
        self.assertFalse(same_issue(f(), f(file="tests/test_rate_limit.py")))

    def test_rephrased_title_is_same(self):
        self.assertTrue(
            same_issue(f(title="NaN 入力で NaN が出る"), f(title="NaN を入れると NaN が出る"))
        )


class TestTasks(unittest.TestCase):
    MD = """# Tasks
## Phase 1: Setup
- [x] T001 作る
## Phase 2: User Story 1 - 制限 (Priority: P1)
### Tests
- [ ] T002 [US1] テスト
- [X] T003 [US1] 実装
## Phase 10: 仕上げ
- [ ] T010 文書
"""

    def test_parse_phases(self):
        phases = parse_phases(self.MD)
        self.assertEqual([len(p.tasks) for p in phases], [1, 2, 1])
        self.assertEqual(len(phases[1].open_tasks), 1)

    def test_find_phase_does_not_confuse_1_and_10(self):
        phases = parse_phases(self.MD)
        self.assertEqual(find_phase(phases, "Phase 1").title, "Phase 1: Setup")
        self.assertEqual(find_phase(phases, "Phase 10").title, "Phase 10: 仕上げ")

    def test_only_checkboxes_may_change(self):
        self.assertEqual(normalize_checkboxes("- [x] T1 a"), normalize_checkboxes("- [ ] T1 a"))
        self.assertNotEqual(normalize_checkboxes("- [x] T1 a"), normalize_checkboxes("- [ ] T1 b"))


if __name__ == "__main__":
    unittest.main()


def _prev(streak, title="NaN 入力で NaN が出る", key="R2-safety-1"):
    return {
        "blocking": [
            {"key": key, "file": "loopdemo/rate_limit.py", "title": title, "streak": streak}
        ]
    }


class TestRepeatedFindings(unittest.TestCase):
    """同じ指摘が直らないとき（作り直しと、repeats による結びつけ）。"""

    def test_repeats_links_even_when_titles_differ(self):
        g = f(title="まったく別の言い方")
        g.repeats = "R2-safety-1"
        (decision, _), fs = run([g], _prev(1), round_no=3, max_rounds=5)
        self.assertEqual(fs[0].streak, 2)
        self.assertEqual(fs[0].prev_key, "R2-safety-1")
        self.assertEqual(decision, FIX)

    def test_repeats_matches_merged_keys(self):
        prev = _prev(1, title="別物")
        prev["blocking"][0]["also_keys"] = ["R2-spec-3"]
        g = f(title="言い換え")
        g.repeats = "R2-spec-3"
        (_, _), fs = run([g], prev, round_no=3, max_rounds=5)
        self.assertEqual(fs[0].streak, 2)

    def test_two_failed_fixes_rebuild_instead_of_escalate(self):
        (decision, reasons), _ = run([f()], _prev(2), [], [1, 1], round_no=3, rebuilds_left=1)
        self.assertEqual(decision, REBUILD)
        self.assertIn("修理 2 回で直らない", reasons[0])

    def test_rebuild_comes_before_round_cap_and_not_decreasing(self):
        (decision, _), _ = run(
            [f()], _prev(2), [], [1, 1], round_no=3, max_rounds=3, rebuilds_left=1
        )
        self.assertEqual(decision, REBUILD)

    def test_no_rebuilds_left_escalates_as_before(self):
        (decision, reasons), _ = run([f()], _prev(2), [], [1, 1], round_no=3, rebuilds_left=0)
        self.assertEqual(decision, ESCALATE)
        self.assertIn("詰まった", reasons[0])

    def test_still_there_after_rebuild_escalates(self):
        (decision, reasons), fs = run(
            [f()], _prev(3), [], [1, 1, 1], round_no=4, max_rounds=5, rebuilds_left=0
        )
        self.assertEqual(fs[0].streak, 4)
        self.assertEqual(decision, ESCALATE)

    def test_rebuild_after_one_failed_fix_when_configured(self):
        (decision, _), _ = run(
            [f()], _prev(1), [], [1], round_no=2, rebuild_after=1, rebuilds_left=1
        )
        self.assertEqual(decision, REBUILD)

    def test_disputes_still_escalate_first(self):
        responses = [{"finding": "R2-safety-1", "action": "disputed", "reason": "仕様外"}]
        (decision, reasons), _ = run(
            [f()], _prev(2), responses, [1, 1], round_no=3, rebuilds_left=1
        )
        self.assertEqual(decision, ESCALATE)
        self.assertIn("割れた", reasons[0])

    def test_missing_fix_is_noted(self):
        fs = classify([f()], CHANGED)
        self.assertIn("直し方（fix）が書かれていない", fs[0].notes)
