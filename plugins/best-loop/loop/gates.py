"""機械チェック（ゲート）。Stop hook とドライバ（run.sh）の両方から呼ぶ。

  best-loop gates                # .loop/state.json のフィーチャーで全ゲート
  best-loop gates --phase "Phase 2"
  best-loop gates --baseline     # unittest ゲートでいま落ちているテスト ID を JSON で出す（承認時に使う）
  best-loop gates --base origin/main   # 仕様なしで、origin/main から変わったファイルに当てる（CI 用）

何を回すかはプロジェクトの .best-loop/config.json に書く（例は templates/config.json）:

  gates    : [{"name", "run", "timeout"}]            シェルで実行し、終了コード 0 なら通過
             [{"name", "type": "unittest", "dirs", "top"}]  Python の unittest。承認時から落ちていたものは対象外
             "run" の中の {changed:*.py} は、base から変わったファイルのうち合うものに置き換わる
  protect  : {"frozen": [...], "append_only": [...]} 承認後に変えてはいけないファイル／行を消してはいけないファイル
  score    : {"run", "file", "thresholds", "in_gates"}  成績を測って記録する。しきい値があれば合否にも使う。
             "in_gates": false なら Stop hook では測らず、承認時とレビューの前に記録だけする

組み込み: 仕様が承認後に変わっていないか（spec-intact）、フェーズのタスクがすべて [x] か（phase-done）。
学んだチェック: レビューで同じ重大指摘が続いたとき、判定役が指摘の check を
  .loop/<feature>/learned-checks.json に足す。仕様の実行中はそれも毎回回す（learned-*）。

終了コード: 0 = 全ゲート通過 / 2 = どれかが落ちた（理由は stderr。Stop hook ではそのまま Claude に渡る）
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loop.common import (
    APPROVAL_NAME,
    BUILTIN_FROZEN,
    LEARNED_CHECKS_NAME,
    PLUGIN_ROOT,
    ROOT,
    ConfigError,
    approval_commit,
    changed_files,
    feature_dir,
    find_phase,
    git,
    git_paths,
    load_config,
    load_state,
    loop_policy,
    match_any,
    normalize_checkboxes,
    parse_phases,
    read_json,
    resolve_spec_dir,
    write_json,
)

MAX_DETAIL_LINES = 15
DEFAULT_TIMEOUT = 600


@dataclass
class Gate:
    name: str
    ok: bool
    detail: str = ""
    info: dict[str, object] = field(default_factory=dict)


def _tail(text: str, n: int = MAX_DETAIL_LINES) -> str:
    lines = text.strip().splitlines()
    return "\n".join(lines[-n:])


def project_python(config: dict[str, Any]) -> str:
    """unittest ゲートで使う Python。設定 > プロジェクトの .venv > この Python。"""
    if config.get("python"):
        return str(ROOT / str(config["python"]))
    venv = ROOT / ".venv" / "bin" / "python"
    return str(venv) if venv.exists() else sys.executable


def _shell(cmd: str, timeout: int, env_extra: dict[str, str] | None = None) -> tuple[int, str]:
    env = dict(os.environ, **(env_extra or {}))
    try:
        proc = subprocess.run(
            ["bash", "-c", cmd],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 124, f"{timeout} 秒で終わらなかったので止めました: {cmd}"
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def _expand_changed(cmd: str, base: str | None) -> str | None:
    """{changed:GLOB[,GLOB]} を変わったファイルに置き換える。対象がなければ None。"""
    start = cmd.find("{changed:")
    if start < 0:
        return cmd
    end = cmd.index("}", start)
    globs = [g.strip() for g in cmd[start + len("{changed:") : end].split(",") if g.strip()]
    files = [f for f in changed_files(base) if match_any(f, globs)]
    if not files:
        return None
    return cmd[:start] + " ".join(shlex.quote(f) for f in files) + cmd[end + 1 :]


# ---- 設定で決まるゲート -----------------------------------------------------


def gate_command(spec: dict[str, Any], base: str | None, env_extra: dict[str, str]) -> Gate:
    name = str(spec.get("name") or spec.get("run"))
    cmd = _expand_changed(str(spec["run"]), base)
    if cmd is None:
        return Gate(name, True, "対象のファイルが変わっていないので省略")
    rc, out = _shell(cmd, int(spec.get("timeout", DEFAULT_TIMEOUT)), env_extra)
    if rc == 0:
        return Gate(name, True)
    hint = f"\n{spec['hint']}" if spec.get("hint") else ""
    return Gate(name, False, f"`{cmd}` が終了コード {rc}:\n{_tail(out)}{hint}")


def run_unittest(spec: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """unittest ゲートのテストを別プロセスで走らせ、結果（total / failing / skipped / missing_dirs）を返す。"""
    helper = PLUGIN_ROOT / "loop" / "unittest_ids.py"
    dirs = [str(d) for d in spec.get("dirs", ["tests"])]
    top = ["--top", str(spec["top"])] if spec.get("top") else []
    proc = subprocess.run(
        [project_python(config), str(helper), *top, *dirs],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=int(spec.get("timeout", DEFAULT_TIMEOUT)),
        check=False,
    )
    try:
        data = json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError) as e:
        raise RuntimeError(f"テストの結果が読めません: {_tail(proc.stderr)}") from e
    if not isinstance(data, dict):
        raise RuntimeError("テストの結果が読めません")
    return data


def failing_tests(spec: dict[str, Any], config: dict[str, Any]) -> tuple[set[str], int]:
    """unittest ゲートのテストを別プロセスで走らせ、落ちたテスト ID と総数を返す。"""
    data = run_unittest(spec, config)
    return set(data["failing"]), int(data["total"])


def gate_unittest(
    spec: dict[str, Any],
    config: dict[str, Any],
    known: set[str],
    approval: dict[str, Any] | None = None,
) -> Gate:
    """新しく落ちたテスト・新しく飛ばされた（skip）テスト・減ったテスト・無いディレクトリで落とす。

    飛ばす・消すは「落ちるテストを通す」いちばん簡単な抜け道なので、承認時点の記録と比べる。
    承認時点の記録（known_skipped / known_totals）がない古い承認では、飛ばしの確認は省く。
    """
    name = str(spec.get("name", "tests"))
    try:
        data = run_unittest(spec, config)
    except (RuntimeError, subprocess.TimeoutExpired) as e:
        return Gate(name, False, str(e))
    failed, total = set(data["failing"]), int(data["total"])
    skipped = set(data.get("skipped", []))
    problems: list[str] = []
    if data.get("missing_dirs"):
        problems.append("テストのディレクトリがありません: " + ", ".join(data["missing_dirs"]))
    new = sorted(failed - known)
    if new:
        problems.append(
            f"新しく落ちたテストが {len(new)} 件（承認時から落ちていたものは除く）:\n"
            + "\n".join(new[:MAX_DETAIL_LINES])
        )
    approval = approval or {}
    if "known_skipped" in approval:
        new_skip = sorted(skipped - set(approval.get("known_skipped", [])))
        if new_skip:
            problems.append(
                f"承認時点より飛ばされた（skip）テストが {len(new_skip)} 件増えています:\n"
                + "\n".join(new_skip[:MAX_DETAIL_LINES])
            )
    known_total = (approval.get("known_totals") or {}).get(name)
    if isinstance(known_total, int) and total < known_total:
        problems.append(f"テストの数が減っています（承認時 {known_total} 件 → いま {total} 件）")
    info: dict[str, object] = {
        "total": total,
        "failed": len(failed),
        "skipped": len(skipped),
        "fixed_known": sorted(known - failed),
    }
    if problems:
        return Gate(name, False, "\n".join(problems), info)
    note = f"{total} 件中、新しい失敗なし"
    if known & failed:
        note += f"（承認時から落ちている {len(known & failed)} 件は対象外）"
    return Gate(name, True, note, info)


def gate_frozen(patterns: list[str], base: str) -> Gate:
    """承認後に変えてはいけないファイル（設定の protect.frozen と組み込み）。"""
    hit = [f for f in changed_files(base, include_deleted=True) if match_any(f, patterns)]
    if hit:
        return Gate(
            "frozen",
            False,
            "承認後に変えてはいけないファイルが変わっています（元に戻してください。変える必要があるなら人に戻す）:\n"
            + "\n".join(hit[:MAX_DETAIL_LINES]),
        )
    return Gate("frozen", True)


def gate_append_only(patterns: list[str], base: str) -> Gate:
    """承認時点にあった行を消していないか（追加は自由、書き換えは削除＋追加なので不可）。テスト向け。"""
    removed = []
    for line in git("diff", "--numstat", base).splitlines():
        _added, deleted, path = line.split("\t", 2)
        if match_any(path, patterns) and deleted not in ("0", "-"):
            removed.append(f"{path}: {deleted} 行削除")
    if removed:
        return Gate(
            "append-only",
            False,
            "承認時点の行が削られています（テストなどは足すだけにしてください）:\n"
            + "\n".join(removed),
        )
    return Gate("append-only", True)


def _pinned_base(feature: str) -> str | None:
    """実行中なら、開始時に記録した承認コミット（.loop/<feature>/start.json の base）。"""
    if load_state() is None:
        return None
    snap = read_json(feature_dir(feature) / "start.json")
    base = snap.get("base") if isinstance(snap, dict) else None
    return str(base) if base else None


def learned_gates(
    config: dict[str, Any], spec_dir: Path, base: str | None, env_extra: dict[str, str]
) -> list[Gate]:
    """判定役がレビューの指摘から昇格させた機械チェック（.loop/<feature>/learned-checks.json）。"""
    if not loop_policy(config).learned_checks:
        return []
    learned = read_json(feature_dir(spec_dir.name) / LEARNED_CHECKS_NAME, default=[]) or []
    out = []
    for c in learned if isinstance(learned, list) else []:
        if not isinstance(c, dict) or not c.get("run"):
            continue
        hint = f"レビューで続けて出た指摘「{c.get('title', '')}」（{c.get('file', '')}）を機械チェックにしたもの。"
        if c.get("fix"):
            hint += f"\n直し方の提案: {c['fix']}"
        spec = {
            "name": str(c.get("name") or "learned"),
            "run": str(c["run"]),
            "timeout": int(c.get("timeout", 120)),
            "hint": hint,
        }
        out.append(gate_command(spec, base, env_extra))
    return out


# ---- 成績 -----------------------------------------------------------------


def run_score(
    config: dict[str, Any], env_extra: dict[str, str] | None = None
) -> tuple[dict[str, Any] | None, str]:
    """score.run を実行し、score.file（なければ標準出力の最後の行）の JSON を返す。"""
    score = config.get("score") or {}
    if not score.get("run"):
        return None, "score が設定されていません"
    rc, out = _shell(str(score["run"]), int(score.get("timeout", DEFAULT_TIMEOUT)), env_extra)
    if rc != 0:
        return None, f"`{score['run']}` が終了コード {rc}:\n{_tail(out)}"
    try:
        if score.get("file"):
            data = json.loads((ROOT / str(score["file"])).read_text(encoding="utf-8"))
        else:
            data = json.loads(out.strip().splitlines()[-1])
    except (OSError, ValueError, IndexError) as e:
        return None, f"成績の JSON が読めません（{e}）"
    if not isinstance(data, dict):
        return None, "成績の JSON はオブジェクトにしてください"
    return data, ""


def check_thresholds(data: dict[str, Any], thresholds: dict[str, Any]) -> list[str]:
    problems = []
    for key, rule in thresholds.items():
        if key not in data:
            problems.append(f"{key} が成績にありません")
            continue
        v = data[key]
        if not isinstance(rule, dict):
            rule = {"equals": rule}
        if "equals" in rule and v != rule["equals"]:
            problems.append(f"{key} = {v}（{rule['equals']} であるべき）")
        if "min" in rule and not (isinstance(v, (int, float)) and v >= rule["min"]):
            problems.append(f"{key} = {v}（{rule['min']} 以上が目標）")
        if "max" in rule and not (isinstance(v, (int, float)) and v <= rule["max"]):
            problems.append(f"{key} = {v}（{rule['max']} 以下が目標）")
    return problems


def score_thresholds(config: dict[str, Any], spec_dir: Path | None) -> dict[str, Any]:
    """設定のしきい値に、仕様のディレクトリの score-target.json（人が承認したもの）を重ねる。"""
    th = dict((config.get("score") or {}).get("thresholds") or {})
    if spec_dir is not None:
        th.update(read_json(spec_dir / "score-target.json", default={}) or {})
    return th


def record_score(data: dict[str, Any], feature: str | None) -> None:
    commit = git("rev-parse", "--short", "HEAD", check=False).strip()
    entry = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "commit": commit, **data}
    out_dir = feature_dir(feature) if feature else ROOT / ".loop"
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "scores.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    write_json(out_dir / "score-last.json", entry)


def gate_score(config: dict[str, Any], spec_dir: Path | None, env_extra: dict[str, str]) -> Gate:
    data, err = run_score(config, env_extra)
    if data is None:
        return Gate("score", False, err)
    record_score(data, spec_dir.name if spec_dir else None)
    keys = (config.get("score") or {}).get("show") or list(data)[:6]
    shown = ", ".join(f"{k}={data.get(k)}" for k in keys)
    problems = check_thresholds(data, score_thresholds(config, spec_dir))
    if problems:
        return Gate(
            "score",
            False,
            "成績が目標に届いていません: " + "; ".join(problems) + f"\n（{shown}）",
            data,
        )
    return Gate("score", True, shown, data)


# ---- 組み込みのゲート -------------------------------------------------------


def gate_spec_intact(spec_dir: Path, base: str) -> Gate:
    """承認後に仕様一式を変えていないか。tasks.md はチェックだけ変えてよい。"""
    problems = []
    rel_dir = spec_dir.relative_to(ROOT)
    if git("status", "--porcelain", "--", str(rel_dir / APPROVAL_NAME)).strip():
        problems.append(f"{APPROVAL_NAME} が承認後に変更されています")
    for name in git_paths("diff", "--name-only", base, "--", str(rel_dir)):
        if Path(name).name not in ("tasks.md", APPROVAL_NAME):
            problems.append(f"{name} が承認後に変更されています")
    for name in git_paths("ls-files", "--others", "--exclude-standard", "--", str(rel_dir)):
        problems.append(f"{name} が承認後に追加されています")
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


def run_gates(
    config: dict[str, Any],
    spec_dir: Path | None,
    phase: str | None,
    base_ref: str | None = None,
) -> list[Gate]:
    """ゲートを順に回す。

    base_ref は仕様がないとき（CI など）の比べる起点。{changed:...} と BEST_LOOP_BASE に使う。
    仕様があるときは承認時点のコミットが起点になり、base_ref は使わない。
    """
    gates: list[Gate] = []
    base: str | None = None
    known: set[str] = set()
    env_extra = {"BEST_LOOP_PROJECT": str(ROOT)}
    if spec_dir is None and base_ref:
        base = git("rev-parse", base_ref).strip()
        env_extra["BEST_LOOP_BASE"] = base
    if spec_dir is not None:
        approval = read_json(spec_dir / APPROVAL_NAME)
        base = approval_commit(spec_dir)
        pinned = _pinned_base(spec_dir.name)
        if pinned is not None and base is not None and pinned != base:
            # 承認コミットは「approval.json を最後にコミットしたもの」なので、実行中に誰かが
            # approval.json ごとコミットすると起点が動き、仕様・frozen・既知の失敗の確認がすり抜ける。
            # 開始時点の承認コミットに固定し、動いていたら止める
            return [
                Gate(
                    "approved",
                    False,
                    f"承認の起点が開始後に変わっています（開始時 {pinned[:7]} → いま {base[:7]}）。"
                    "実行中に approval.json を含むコミットがあったためです。人が確かめて承認し直してください。",
                )
            ]
        if approval is None or base is None:
            return [
                Gate(
                    "approved",
                    False,
                    f"{spec_dir.relative_to(ROOT)} は承認されていません（人が best-loop approve を実行してコミットします）",
                )
            ]
        known = set(approval.get("known_failures", []))
        env_extra.update({"BEST_LOOP_SPEC_DIR": str(spec_dir), "BEST_LOOP_BASE": base})
        gates.append(gate_spec_intact(spec_dir, base))
        protect = config.get("protect") or {}
        gates.append(gate_frozen([*BUILTIN_FROZEN, *protect.get("frozen", [])], base))
        if protect.get("append_only"):
            gates.append(gate_append_only(list(protect["append_only"]), base))
    stopped = False
    for spec in config.get("gates", []):
        if spec.get("type") == "unittest":
            gates.append(gate_unittest(spec, config, known, approval))
        else:
            gates.append(gate_command(spec, base, env_extra))
        if spec.get("stop_on_fail") and not gates[-1].ok:
            stopped = True
            break  # 例: ビルドが落ちたら後のチェックは意味がない
    if spec_dir is not None and not stopped and not phase:
        # 学んだチェックは仕上がり全体に対するものなので、フェーズの途中（--phase）では回さない
        gates += learned_gates(config, spec_dir, base, env_extra)
    score = config.get("score") or {}
    if score.get("run") and score.get("in_gates", True) and all(g.ok for g in gates):
        gates.append(gate_score(config, spec_dir, env_extra))
    if spec_dir is not None and phase:
        gates.append(gate_phase_done(spec_dir, phase))
    return gates


def report(gates: list[Gate]) -> str:
    lines = []
    for g in gates:
        mark = "OK  " if g.ok else "FAIL"
        lines.append(f"[{mark}] {g.name}" + (f": {g.detail.splitlines()[0]}" if g.detail else ""))
    for g in [g for g in gates if not g.ok]:
        lines.append(f"\n--- {g.name} ---\n{g.detail}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--spec-dir", help="specs/NNN-xxx（省略時は .loop/state.json）")
    ap.add_argument("--phase", help="このフェーズのタスクがすべて [x] かも確かめる")
    ap.add_argument(
        "--base",
        help="仕様なしで回すとき（CI など）の比べる起点。例: origin/main。{changed:...} の対象になる",
    )
    ap.add_argument(
        "--baseline",
        action="store_true",
        help="unittest ゲートで落ちているテスト ID を JSON で出す",
    )
    args = ap.parse_args(argv)

    try:
        config = load_config()
    except ConfigError as e:
        print(e, file=sys.stderr)
        return 2

    if args.baseline:
        failing: set[str] = set()
        total = 0
        for spec in config.get("gates", []):
            if spec.get("type") == "unittest":
                ids, n = failing_tests(spec, config)
                failing |= ids
                total += n
        print(json.dumps({"total": total, "failing": sorted(failing)}, ensure_ascii=False))
        return 0

    state = load_state() or {}
    raw = args.spec_dir or state.get("spec_dir")
    spec_dir = resolve_spec_dir(raw) if raw else None
    phase = args.phase or state.get("phase")

    if spec_dir is not None and args.base:
        print(
            "--base は仕様なしで回すときだけ使えます（仕様があれば承認時点が起点）", file=sys.stderr
        )
        return 2
    gates = run_gates(config, spec_dir, phase, base_ref=args.base)
    ok = all(g.ok for g in gates)
    text = report(gates)
    if spec_dir is not None:
        out_dir = feature_dir(spec_dir.name)
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        summary = " ".join(f"{g.name}={'ok' if g.ok else 'FAIL'}" for g in gates)
        with (out_dir / "gates.log").open("a", encoding="utf-8") as f:
            f.write(f"{stamp} phase={phase or '-'} {'PASS' if ok else 'BLOCK'} {summary}\n")
        write_json(out_dir / "gates-last.json", [asdict(g) for g in gates])
    print(text, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
