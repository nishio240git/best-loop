"""機械チェック（ゲート）。Stop hook とドライバ（loop/run.sh）の両方から呼ぶ。

  python3 loop/gates.py            # .loop/state.json のフィーチャーで全ゲート
  python3 loop/gates.py --baseline # いま落ちているテストの ID を JSON で出す（承認時に使う）

終了コード: 0 = 全ゲート通過 / 2 = どれかが落ちた（理由は stderr。Stop hook ではそのまま Claude に渡る）
"""

from __future__ import annotations

import argparse
import io
import json
import subprocess
import sys
import time
import unittest
from dataclasses import asdict, dataclass, field
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loop.common import (
    APPROVAL_NAME,
    ROOT,
    approval_commit,
    changed_files,
    feature_dir,
    find_phase,
    git,
    load_state,
    normalize_checkboxes,
    parse_phases,
    read_json,
)

TEST_DIRS = ("tests", "loop/tests")
PY_DIRS = ("loopdemo", "loop")
MAX_DETAIL_LINES = 15


@dataclass
class Gate:
    name: str
    ok: bool
    detail: str = ""
    info: dict[str, object] = field(default_factory=dict)


def _tool(module: str, *args: str) -> tuple[bool, str]:
    """python -m <tool> を実行する。入っていなければ失敗扱い（黙って飛ばさない）。"""
    proc = subprocess.run(
        [sys.executable, "-m", module, *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    out = (proc.stdout + proc.stderr).strip()
    if proc.returncode != 0 and f"No module named {module}" in out:
        return (
            False,
            f"{module} が入っていません。pip install -r requirements-dev.txt を実行してください。",
        )
    return proc.returncode == 0, out


def _tail(text: str, n: int = MAX_DETAIL_LINES) -> str:
    lines = text.strip().splitlines()
    return "\n".join(lines[-n:])


def failing_tests() -> tuple[set[str], int]:
    """TEST_DIRS のテストを走らせ、落ちた（失敗・エラー）テスト ID と総数を返す。"""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for d in TEST_DIRS:
        if (ROOT / d).is_dir():
            suite.addTests(loader.discover(start_dir=str(ROOT / d), top_level_dir=str(ROOT)))
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
    failed = {t.id() for t, _ in result.failures + result.errors}
    failed |= {t.id() for t in result.unexpectedSuccesses}
    return failed, result.testsRun


# ---- 個々のゲート -----------------------------------------------------------


def gate_spec_intact(spec_dir: Path, base: str) -> Gate:
    """承認後に spec.md / plan.md を変えていないか。tasks.md はチェックだけ変えてよい。"""
    problems = []
    rel_dir = spec_dir.resolve().relative_to(ROOT)
    if git("status", "--porcelain", "--", str(rel_dir / APPROVAL_NAME)).strip():
        problems.append(f"{APPROVAL_NAME} が承認後に変更されています")
    for name in ("spec.md", "plan.md"):
        if git("diff", "--name-only", base, "--", str(rel_dir / name)).strip():
            problems.append(f"{name} が承認後に変更されています")
    tasks_rel = rel_dir / "tasks.md"
    before = git("show", f"{base}:{tasks_rel}", check=False)
    now = (spec_dir / "tasks.md").read_text(encoding="utf-8")
    if normalize_checkboxes(before) != normalize_checkboxes(now):
        problems.append("tasks.md のチェック以外の部分が承認後に変更されています")
    if problems:
        return Gate(
            "spec-intact",
            False,
            "\n".join(problems)
            + "\n仕様を変えたいときは実装を止めて人に戻してください（承認のやり直しが必要です）。",
        )
    return Gate("spec-intact", True)


def gate_ruff() -> Gate:
    ok, out = _tool("ruff", "check", ".")
    return Gate("ruff-check", ok, "" if ok else _tail(out))


def gate_format(base: str | None) -> Gate:
    files = [
        f
        for f in (changed_files(base) if base else [])
        if f.endswith(".py") and f.split("/")[0] in PY_DIRS + TEST_DIRS[:1]
    ]
    if not files:
        return Gate("ruff-format", True, "変更された Python ファイルなし")
    ok, out = _tool("ruff", "format", "--check", *files)
    hint = "\npython3 -m ruff format <file> で整形できます。"
    return Gate("ruff-format", ok, "" if ok else _tail(out) + hint)


def gate_mypy() -> Gate:
    ok, out = _tool("mypy")
    return Gate("mypy", ok, "" if ok else _tail(out))


def gate_compile() -> Gate:
    ok, out = _tool("compileall", "-q", *PY_DIRS)
    return Gate("compile", ok, "" if ok else _tail(out))


def gate_tests(known: set[str]) -> Gate:
    failed, total = failing_tests()
    new = sorted(failed - known)
    fixed = sorted(known - failed)
    info: dict[str, object] = {"total": total, "failed": len(failed), "fixed_known": fixed}
    if new:
        return Gate(
            "tests",
            False,
            f"新しく落ちたテストが {len(new)} 件（承認時から落ちていたものは除く）:\n"
            + "\n".join(new[:MAX_DETAIL_LINES]),
            info,
        )
    note = f"{total} 件中、新しい失敗なし"
    if known & failed:
        note += f"（承認時から落ちている {len(known & failed)} 件は対象外）"
    return Gate("tests", True, note, info)


def gate_tests_not_weakened(base: str) -> Gate:
    """承認時点にあったテストの行を消していないか（追加は自由、書き換えは削除＋追加なので不可）。"""
    removed = []
    for d in TEST_DIRS[:1]:
        for line in git("diff", "--numstat", base, "--", d).splitlines():
            added, deleted, path = line.split("\t", 2)
            if deleted not in ("0", "-"):
                removed.append(f"{path}: {deleted} 行削除")
    if removed:
        return Gate(
            "tests-not-weakened",
            False,
            "承認時点のテストが削られています。テストは足すだけにしてください:\n"
            + "\n".join(removed),
        )
    return Gate("tests-not-weakened", True)


def gate_phase_done(spec_dir: Path, phase_key: str) -> Gate:
    phases = parse_phases((spec_dir / "tasks.md").read_text(encoding="utf-8"))
    phase = find_phase(phases, phase_key)
    if phase is None:
        return Gate("phase-done", False, f"tasks.md に『{phase_key}』が見つかりません")
    if phase.open_tasks:
        lines = "\n".join(f"- [ ] {t.text}" for t in phase.open_tasks[:MAX_DETAIL_LINES])
        return Gate(
            "phase-done",
            False,
            f"『{phase.title}』に未完了のタスクがあります（終えたら tasks.md で [x] に）:\n{lines}",
        )
    return Gate("phase-done", True, phase.title)


# ---- まとめ ---------------------------------------------------------------


def run_gates(spec_dir: Path | None, phase: str | None) -> list[Gate]:
    gates: list[Gate] = []
    base = known = None
    if spec_dir is not None:
        approval = read_json(spec_dir / APPROVAL_NAME)
        base = approval_commit(spec_dir)
        if approval is None or base is None:
            return [
                Gate(
                    "approved",
                    False,
                    f"{spec_dir} は承認されていません（人が loop/approve.py を実行してコミットします）",
                )
            ]
        known = set(approval.get("known_failures", []))
        gates.append(gate_spec_intact(spec_dir, base))
    gates += [gate_ruff(), gate_format(base), gate_mypy(), gate_compile()]
    gates.append(gate_tests(known or set()))
    if base is not None:
        gates.append(gate_tests_not_weakened(base))
    if spec_dir is not None and phase:
        gates.append(gate_phase_done(spec_dir, phase))
    return gates


def report(gates: list[Gate]) -> str:
    lines = []
    for g in gates:
        mark = "OK  " if g.ok else "FAIL"
        lines.append(f"[{mark}] {g.name}" + (f": {g.detail.splitlines()[0]}" if g.detail else ""))
    failed = [g for g in gates if not g.ok]
    for g in failed:
        lines.append(f"\n--- {g.name} ---\n{g.detail}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--spec-dir", type=Path, help="specs/NNN-xxx（省略時は .loop/state.json）")
    ap.add_argument("--phase", help="このフェーズのタスクがすべて [x] かも確かめる")
    ap.add_argument("--baseline", action="store_true", help="落ちているテスト ID を JSON で出す")
    args = ap.parse_args(argv)

    if args.baseline:
        failed, total = failing_tests()
        print(json.dumps({"total": total, "failing": sorted(failed)}, ensure_ascii=False))
        return 0

    state = load_state() or {}
    spec_dir = args.spec_dir or (Path(state["spec_dir"]) if state.get("spec_dir") else None)
    if spec_dir is not None and not spec_dir.is_absolute():
        spec_dir = ROOT / spec_dir
    phase = args.phase or state.get("phase")

    gates = run_gates(spec_dir, phase)
    ok = all(g.ok for g in gates)
    text = report(gates)
    if spec_dir is not None:
        out_dir = feature_dir(spec_dir.name)
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        summary = " ".join(f"{g.name}={'ok' if g.ok else 'FAIL'}" for g in gates)
        with (out_dir / "gates.log").open("a", encoding="utf-8") as f:
            f.write(f"{stamp} phase={phase or '-'} {'PASS' if ok else 'BLOCK'} {summary}\n")
        (out_dir / "gates-last.json").write_text(
            json.dumps([asdict(g) for g in gates], ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(text, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
