"""パイプラインの小さな操作をまとめたコマンド。run.sh と /best-loop:loop-run スキルから呼ぶ。

best-loop ctl start specs/001-x   # 実行中の印（.loop/state.json）を立てる。Stop hook がゲートに切り替わる
best-loop ctl phases --open       # 未完了タスクのあるフェーズ名を1行ずつ
best-loop ctl phase "Phase 3"     # いま実装しているフェーズ（--clear で外す）
best-loop ctl prepare-round 1     # レビュー用の差分・変更ファイル一覧・参考資料の一覧を round-1/ に書く
best-loop ctl next-round          # 次のラウンド番号
best-loop ctl review-settings     # レビューの観点（カンマ区切り）と上限ラウンドを1行で
best-loop ctl extract RAW OUT     # claude -p --output-format json の出力から JSON を取り出す
best-loop ctl pr-body             # PR 本文を .loop/<feature>/pr-body.md に書く
best-loop ctl stop                # 実行中の印を外す
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loop.common import (
    APPROVAL_NAME,
    BUILTIN_FROZEN,
    ROOT,
    STATE_FILE,
    approval_commit,
    changed_files,
    feature_dir,
    git,
    load_config,
    load_state,
    parse_phases,
    read_json,
    resolve_spec_dir,
    review_settings,
    write_json,
)
from loop.gates import gate_frozen


def _spec_dir(state: dict[str, Any] | None = None) -> Path:
    state = state or load_state()
    if not state:
        raise SystemExit("実行中のパイプラインがありません（loopctl.py start を先に）")
    return ROOT / str(state["spec_dir"])


def cmd_start(args: argparse.Namespace) -> int:
    config = load_config()  # 設定がなければここで止める
    spec_dir = resolve_spec_dir(args.spec_dir)
    base = approval_commit(spec_dir) if (spec_dir / APPROVAL_NAME).exists() else None
    if base is None:
        print(
            f"{spec_dir.relative_to(ROOT)} は承認されていません。人が best-loop approve で承認してください。"
        )
        return 1
    protect = config.get("protect") or {}
    frozen = gate_frozen([*BUILTIN_FROZEN, *protect.get("frozen", [])], base)
    if not frozen.ok:
        print(
            "開始できません。frozen なファイルが承認時点からすでに変わっています"
            "（ループの前に人が元に戻すか、変更ごと承認し直してください）:\n" + frozen.detail
        )
        return 1
    write_json(
        STATE_FILE,
        {
            "spec_dir": str(spec_dir.relative_to(ROOT)),
            "feature": spec_dir.name,
            "phase": None,
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        },
    )
    print(f"開始: {spec_dir.name}（base {str(approval_commit(spec_dir))[:7]}）")
    return 0


def cmd_stop(_: argparse.Namespace) -> int:
    STATE_FILE.unlink(missing_ok=True)
    return 0


def cmd_phase(args: argparse.Namespace) -> int:
    state = load_state()
    if not state:
        raise SystemExit("実行中のパイプラインがありません")
    state["phase"] = None if args.clear else args.key
    write_json(STATE_FILE, state)
    return 0


def phase_key(title: str) -> str:
    """'Phase 3: User Story 1 - ...' → 'Phase 3'。コロンがなければ見出し全体。"""
    return title.split(":", 1)[0].strip()


def cmd_phases(args: argparse.Namespace) -> int:
    spec_dir = ROOT / args.spec_dir if args.spec_dir else _spec_dir()
    for p in parse_phases((spec_dir / "tasks.md").read_text(encoding="utf-8")):
        if args.open and not p.open_tasks:
            continue
        print(phase_key(p.title))
    return 0


def cmd_next_round(_: argparse.Namespace) -> int:
    fdir = feature_dir(_spec_dir().name)
    nums = [
        int(m.group(1)) for d in fdir.glob("round-*") if (m := re.match(r"round-(\d+)$", d.name))
    ]
    done = [n for n in nums if (fdir / f"round-{n}" / "verdict.json").exists()]
    print(max(done, default=0) + 1)
    return 0


def cmd_prepare_round(args: argparse.Namespace) -> int:
    spec_dir = _spec_dir()
    base = approval_commit(spec_dir)
    assert base is not None
    rd = feature_dir(spec_dir.name) / f"round-{args.n}"
    rd.mkdir(parents=True, exist_ok=True)
    files = [f for f in changed_files(base) if not f.startswith(".loop/")]
    (rd / "changed-files.txt").write_text("\n".join(files) + "\n", encoding="utf-8")
    patch = git("diff", base)
    for f in git("ls-files", "--others", "--exclude-standard").splitlines():
        if f.startswith(".loop/"):
            continue
        proc = subprocess.run(
            ["git", "diff", "--no-index", "--", "/dev/null", f],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        patch += proc.stdout
    (rd / "diff.patch").write_text(patch, encoding="utf-8")
    # レビュー役に読ませる参考資料（設定の review.context と最新の成績）
    config = load_config()
    _, _, context = review_settings(config)
    lines = [f"- {c}" for c in context]
    score = config.get("score") or {}
    if score.get("run") and not score.get("in_gates", True):
        # 成績を合否に使わない設定でも、レビューの前に測って記録だけはする
        from loop.gates import record_score, run_score

        data, err = run_score(config)
        if data is not None:
            record_score(data, spec_dir.name)
        else:
            lines.append(f"- （成績を測れませんでした: {err.splitlines()[0]}）")
    last = feature_dir(spec_dir.name) / "score-last.json"
    if last.exists():
        lines.append(f"- {last.relative_to(ROOT)}（最新の成績）")
    approval = read_json(spec_dir / APPROVAL_NAME) or {}
    if approval.get("baseline_score"):
        lines.append(
            f"- {(spec_dir / APPROVAL_NAME).relative_to(ROOT)} の baseline_score（承認時点の成績）"
        )
    (rd / "context.md").write_text(
        "# このリポジトリでレビュー前に読むもの\n\n" + ("\n".join(lines) or "（なし）") + "\n",
        encoding="utf-8",
    )
    print(f"{rd.relative_to(ROOT)}: 変更 {len(files)} ファイル")
    return 0


def cmd_review_settings(_: argparse.Namespace) -> int:
    perspectives, max_rounds, _ctx = review_settings(load_config())
    print(f"{','.join(perspectives)} {max_rounds}")
    return 0


def extract_json(raw: str) -> dict[str, Any]:
    """--output-format json の結果から構造化出力を取り出す。だめなら result 本文の JSON を探す。"""
    data = json.loads(raw)
    if isinstance(data, dict) and isinstance(data.get("structured_output"), dict):
        structured: dict[str, Any] = data["structured_output"]
        return structured
    text = data.get("result", "") if isinstance(data, dict) else ""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("JSON が見つからない")
    obj = json.loads(m.group(0))
    if not isinstance(obj, dict):
        raise ValueError("JSON がオブジェクトではない")
    return obj


def cmd_extract(args: argparse.Namespace) -> int:
    try:
        obj = extract_json(Path(args.raw).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        # 出力ファイルを作らない → 判定役が「結果が読めない」として人に回す（安全側）
        print(f"{args.raw}: 取り出せませんでした（{e}）", file=sys.stderr)
        return 1
    write_json(Path(args.out), obj)
    return 0


def cmd_pr_body(_: argparse.Namespace) -> int:
    spec_dir = _spec_dir()
    fdir = feature_dir(spec_dir.name)
    approval = read_json(spec_dir / APPROVAL_NAME) or {}
    gates = read_json(fdir / "gates-last.json", default=[]) or []
    verdicts = [
        v
        for v in (read_json(d / "verdict.json") for d in sorted(fdir.glob("round-*")))
        if isinstance(v, dict)
    ]
    rel = spec_dir.relative_to(ROOT)
    out = [
        f"仕様 `{rel}` をループ型パイプライン（実装 → 機械チェック → 観点別レビュー）で実装しました。",
        "",
        f"- 仕様の承認: {approval.get('approved_by', '?')}（{approval.get('approved_at', '?')}）",
        "- 機械チェック: " + ", ".join(f"{g['name']} {'OK' if g['ok'] else 'FAIL'}" for g in gates),
    ]
    if verdicts:
        last = verdicts[-1]
        out.append(
            f"- レビュー: {len(verdicts)} ラウンドで {last['decision']}（{'; '.join(last['reasons'])}）"
        )
        out += ["", "## レビューの経過", ""]
        for v in verdicts:
            out.append(f"- ラウンド{v['round']}: {v['decision']}、重大 {len(v['blocking'])} 件")
        rest = [
            f for f in verdicts[-1].get("others", []) if f["status"] in ("deferred", "downgraded")
        ]
        if rest:
            out += ["", "## 持ち越した軽い指摘（直していません）", ""]
            out += [f"- [{f['severity']}] {f['file']} — {f['title']}" for f in rest]
        scope = [f for f in verdicts[-1].get("others", []) if f["status"] == "out_of_scope"]
        if scope:
            out += ["", "## 範囲外の指摘（別件）", ""]
            out += [f"- [{f['severity']}] {f['file']} — {f['title']}" for f in scope]
    base_score = approval.get("baseline_score")
    last_score = read_json(fdir / "score-last.json")
    if base_score or last_score:
        shown: dict[str, Any] = last_score or base_score or {}
        keys = (load_config().get("score") or {}).get("show") or list(shown)[:6]
        out += ["", "## 成績", "", "| 項目 | 承認時点 | 最新 |", "| :- | -: | -: |"]
        for k in keys:
            out.append(
                f"| {k} | {(base_score or {}).get(k, '-')} | {(last_score or {}).get(k, '-')} |"
            )
    out += ["", f"記録: `.loop/{spec_dir.name}/`（ゲートのログ、成績、各ラウンドの指摘と判定）"]
    path = fdir / "pr-body.md"
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(path.relative_to(ROOT))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start")
    s.add_argument("spec_dir")
    s.set_defaults(fn=cmd_start)
    sub.add_parser("stop").set_defaults(fn=cmd_stop)
    s = sub.add_parser("phase")
    s.add_argument("key", nargs="?")
    s.add_argument("--clear", action="store_true")
    s.set_defaults(fn=cmd_phase)
    s = sub.add_parser("phases")
    s.add_argument("--open", action="store_true")
    s.add_argument("--spec-dir")
    s.set_defaults(fn=cmd_phases)
    sub.add_parser("next-round").set_defaults(fn=cmd_next_round)
    sub.add_parser("review-settings").set_defaults(fn=cmd_review_settings)
    s = sub.add_parser("prepare-round")
    s.add_argument("n", type=int)
    s.set_defaults(fn=cmd_prepare_round)
    s = sub.add_parser("extract")
    s.add_argument("raw")
    s.add_argument("out")
    s.set_defaults(fn=cmd_extract)
    sub.add_parser("pr-body").set_defaults(fn=cmd_pr_body)
    args = ap.parse_args(argv)
    rc: int = args.fn(args)
    return rc


if __name__ == "__main__":
    sys.exit(main())
