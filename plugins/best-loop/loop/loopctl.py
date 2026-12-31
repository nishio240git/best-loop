"""パイプラインの小さな操作をまとめたコマンド。run.sh と /best-loop:loop-run スキルから呼ぶ。

best-loop ctl start specs/001-x   # 実行中の印（.loop/state.json）を立て、開始時点の状態を記録する（--resume で続きから）
best-loop ctl phases --open       # 未完了タスクのあるフェーズ名を1行ずつ
best-loop ctl phase "Phase 3"     # いま実装しているフェーズ（--clear で外す）
best-loop ctl prepare-round 1     # レビュー用の差分・変更ファイル一覧・参考資料の一覧を round-1/ に書く
best-loop ctl next-round          # 次のラウンド番号
best-loop ctl review-settings     # レビューの観点（カンマ区切り）と上限ラウンドを1行で
best-loop ctl extract RAW OUT     # claude -p --output-format json の出力から JSON を取り出す
best-loop ctl pr-body             # PR 本文を .loop/<feature>/pr-body.md に書く
best-loop ctl stop                # 実行中の印を外す
best-loop ctl plugin-args         # claude に足す引数（プラグインが入っていなければ --plugin-dir <このプラグイン>）
best-loop ctl check-agents        # レビュー観点ごとのレビュー役（agents/review-<観点>.md）があるか
best-loop ctl rebuilds-left       # あと何回作り直せるか
best-loop ctl rebuild --round N   # 修理をやめ、実装を開始時点に戻す（前の試みは .loop/<feature>/attempts/ に残す）
best-loop ctl usage [FEATURE]     # .loop/<feature>/ の記録から、役ごとの出力トークンと費用を集計する（比較実験用）
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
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
    LEARNED_CHECKS_NAME,
    PLUGIN_ROOT,
    REBUILDS_NAME,
    ROOT,
    STATE_FILE,
    approval_commit,
    feature_dir,
    git,
    git_paths,
    load_config,
    load_state,
    loop_policy,
    parse_phases,
    read_json,
    resolve_spec_dir,
    review_settings,
    write_json,
)
from loop.gates import gate_frozen
from loop.scope import (
    DIRTY_MODES,
    dirty_paths,
    load_snapshot,
    new_untracked,
    run_files,
    run_patch,
    take_snapshot,
)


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
    feature = spec_dir.name
    rel_spec = spec_dir.relative_to(ROOT)
    resume = getattr(args, "resume", False)
    start_path = feature_dir(feature) / "start.json"
    mode = loop_policy(config).dirty_start
    if mode not in DIRTY_MODES:
        print(f"dirty_start（LOOP_DIRTY_START）は {' / '.join(DIRTY_MODES)} のどれかです（{mode}）")
        return 1
    if resume and start_path.exists():
        snap = load_snapshot(feature, base)
        note = "続きから（開始時点の記録を使う）"
    elif resume:
        # 以前の版で始めた実行の続き（または承認し直したあと）: 開始時点が分からないので、
        # 以前どおり承認時点から比べる。別の仕様の変更が混ざりうるので、はっきり知らせる
        snap = load_snapshot(feature, base)
        note = "続きから（開始時点の記録がないので承認時点から比べる）"
        dirty = dirty_paths(base)
        if dirty:
            print(
                "注意: 開始時点の記録がないので、承認時点から変わったファイルがすべてレビューに入ります"
                f"（{len(dirty)} ファイル: {', '.join(dirty[:5])}{' ほか' if len(dirty) > 5 else ''}）。"
                "別の仕様の変更が含まれていないか確かめてください。"
            )
    else:
        dirty = dirty_paths(base)
        if dirty and mode == "stop":
            listed = "\n".join(f"  {p}" for p in dirty[:20])
            more = f"\n  ほか {len(dirty) - 20} 件" if len(dirty) > 20 else ""
            print(
                f"開始できません。承認時点から変わっているファイルがあります（{rel_spec} の実行の変更と"
                f"区別できないので、レビューに混ざります）:\n{listed}{more}\n"
                "どれかを選んでください:\n"
                "  - 別の仕様の作業なら、コミットしてから承認し直す"
                f"（git commit → best-loop approve {rel_spec}）\n"
                f"  - この仕様の前回の実行の続きなら: best-loop run {rel_spec} --review\n"
                "  - このまま、いまの状態からの変更だけをレビューする: LOOP_DIRTY_START=exclude を付けて実行"
            )
            return 1
        snap = take_snapshot(feature, base)
        note = (
            f"開始時点の変更 {len(snap['dirty'])} ファイルはレビューから除外"
            if snap["dirty"]
            else "承認時点から"
        )
    write_json(
        STATE_FILE,
        {
            "spec_dir": str(rel_spec),
            "feature": feature,
            "phase": None,
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        },
    )
    print(f"開始: {feature}（base {base[:7]}、レビューの範囲: {note}）")
    if snap.get("dirty"):
        print(
            "  除外: "
            + ", ".join(snap["dirty"][:10])
            + (" ほか" if len(snap["dirty"]) > 10 else "")
        )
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
    # レビューの範囲は「この実行を始めた時点から」の変更だけ（loop/scope.py）
    snap = load_snapshot(spec_dir.name, base)
    files = run_files(snap)
    (rd / "changed-files.txt").write_text("\n".join(files) + "\n", encoding="utf-8")
    (rd / "diff.patch").write_text(run_patch(snap), encoding="utf-8")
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
    excluded = (
        f"（開始時点の変更 {len(snap['dirty'])} ファイルは除外）" if snap.get("dirty") else ""
    )
    print(f"{rd.relative_to(ROOT)}: 変更 {len(files)} ファイル{excluded}")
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
    if (fdir / "no-review").exists():
        out.insert(2, "- レビュー: なし（LOOP_NO_REVIEW=1。機械チェックだけの比較条件）")
    rebuilds = read_json(fdir / REBUILDS_NAME, default=[]) or []
    if rebuilds:
        out += ["", "## 作り直し", ""]
        out += [
            f"- {r['attempt']} 回目: ラウンド{r['round']} の判定で、承認時点から実装し直した"
            f"（前の試みは `{r['saved']}`）"
            for r in rebuilds
        ]
    learned = read_json(fdir / LEARNED_CHECKS_NAME, default=[]) or []
    if learned:
        out += ["", "## レビューの指摘から足した機械チェック", ""]
        out += [f"- `{c['name']}`（{c.get('title', '')}）: `{c['run']}`" for c in learned]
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


# ---- プラグインの読み込み -----------------------------------------------------


def _installed_plugin(claude: str) -> dict[str, Any] | None:
    """claude plugin list --json から、有効な best-loop を探す。調べられなければ None。"""
    try:
        proc = subprocess.run(
            [claude, "plugin", "list", "--json"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        items = json.loads(proc.stdout) if proc.returncode == 0 else []
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("id") or item.get("name") or "")
        if name.split("@", 1)[0] != "best-loop":
            continue
        if item.get("enabled") or item.get("projectEnabled"):
            return item
    return None


def plugin_args(mode: str, claude: str, extra: str) -> tuple[list[str], str]:
    """(claude に足す引数, 説明)。

    レビュー役（--agent best-loop:review-*）も実装役の Stop hook・PreToolUse hook も、プラグインが
    読み込まれていないと動かない。12/29 の基準値取りでは、プラグインをインストールしていない PC で
    レビュー役が見つからず、LOOP_CLAUDE_ARGS="--plugin-dir ..." で回避していた。

      auto（既定）: インストール済みで有効なら何も足さない。なければこのプラグインを --plugin-dir で読む
      dir        : 常に --plugin-dir（インストール版も有効だと二重に読み込まれるので、そのときは無効にする）
      installed  : 何も足さない（以前の動き）
    LOOP_CLAUDE_ARGS にすでに --plugin-dir があれば何も足さない。
    """
    here = str(PLUGIN_ROOT)
    if "--plugin-dir" in extra or mode == "installed":
        return [], "プラグイン: 追加の指定なし（LOOP_CLAUDE_ARGS かインストール版を使う）"
    if mode == "dir":
        return ["--plugin-dir", here], f"プラグイン: --plugin-dir {here}"
    found = _installed_plugin(claude)
    if found is None:
        return ["--plugin-dir", here], (
            f"プラグイン: インストールされていないので --plugin-dir {here} で読み込みます"
        )
    where = str(found.get("readFromFolder") or found.get("installPath") or "?")
    note = f"プラグイン: インストール版 {found.get('id')}（{where}）を使います"
    try:
        same = Path(where).resolve() == PLUGIN_ROOT
    except OSError:
        same = False
    if not same:
        note += (
            f"。このクローン（{here}）と場所が違うので、中身が古い可能性があります。"
            "このクローンを使うなら、インストール版を無効にして LOOP_PLUGIN=dir"
        )
    return [], note


def cmd_plugin_args(_: argparse.Namespace) -> int:
    mode = os.environ.get("LOOP_PLUGIN", "auto").strip() or "auto"
    if mode not in ("auto", "dir", "installed"):
        print(f"LOOP_PLUGIN は auto / dir / installed のどれかです（{mode}）", file=sys.stderr)
        return 2
    claude = os.environ.get("CLAUDE_BIN", "claude")
    args, note = plugin_args(mode, claude, os.environ.get("LOOP_CLAUDE_ARGS", ""))
    print(note, file=sys.stderr)
    print(" ".join(shlex.quote(a) for a in args))
    return 0


def cmd_check_agents(_: argparse.Namespace) -> int:
    perspectives = os.environ.get("LOOP_PERSPECTIVES") or ",".join(
        review_settings(load_config())[0]
    )
    missing = [
        p
        for p in (x.strip() for x in perspectives.split(","))
        if p and not (PLUGIN_ROOT / "agents" / f"review-{p}.md").exists()
    ]
    if missing:
        print(
            "レビュー役が見つかりません: "
            + ", ".join(f"review-{p}" for p in missing)
            + f"（{PLUGIN_ROOT / 'agents'} にある観点だけ使えます）"
        )
        return 1
    return 0


# ---- 3. 作り直し ----------------------------------------------------------------


def rebuilds_left(feature: str) -> int:
    done = read_json(feature_dir(feature) / REBUILDS_NAME, default=[]) or []
    return max(0, loop_policy(load_config(required=False)).max_rebuilds - len(done))


def cmd_rebuilds_left(_: argparse.Namespace) -> int:
    print(rebuilds_left(_spec_dir().name))
    return 0


def cmd_rebuild(args: argparse.Namespace) -> int:
    """修理をやめて作り直す。実装を開始時点に戻し、前の試みを .loop に残す。

    戻すのは「開始時点から変わった追跡ファイル」と「開始時点にはなかった未追跡ファイル」だけ。
    開始時点に別の仕様の変更があった（LOOP_DIRTY_START=exclude）ときは、それは開始時点の中身に戻す
    （消さない）。開始のあとにコミットがある（HEAD が開始時点と違う）ときは、何を戻すべきか
    決められないので戻さない。
    """
    spec_dir = _spec_dir()
    feature = spec_dir.name
    fdir = feature_dir(feature)
    base = approval_commit(spec_dir)
    assert base is not None
    if rebuilds_left(feature) <= 0:
        print("作り直しの上限に達しています（review.max_rebuilds）。")
        return 1
    snap = load_snapshot(feature, base)
    start = str(snap["start_commit"])
    head = git("rev-parse", "HEAD").strip()
    if head != snap["head"]:
        print(
            f"開始のあとにコミットがあるので（HEAD {head[:7]} ≠ 開始時点 {str(snap['head'])[:7]}）、"
            "作り直せません。人が判断してください。"
        )
        return 1
    done = read_json(fdir / REBUILDS_NAME, default=[]) or []
    n = len(done) + 1
    adir = fdir / "attempts" / f"attempt-{n}"
    adir.mkdir(parents=True, exist_ok=True)

    tracked = [p for p in git_paths("diff", "--name-only", start) if not p.startswith(".loop/")]
    added_untracked = new_untracked(snap)

    # 前の試みを残す（追跡ファイルは差分、新しい未追跡ファイルはコピー）
    (adir / "tracked.patch").write_text(
        git("diff", "--no-renames", "--binary", start, "--", ".", ":(exclude).loop"),
        encoding="utf-8",
    )
    for rel in added_untracked:
        src = ROOT / rel
        dst = adir / "untracked" / rel
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True)
        elif src.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

    # 開始時点に戻す。作業ツリーは開始時点の中身に、index は HEAD に（開始時点に未コミットだった
    # 変更は未コミットのまま戻る）。開始時点になかったのに index に載ったファイルは外して消す
    in_start = (
        set(git_paths("ls-tree", "-r", "--name-only", start, "--", *tracked)) if tracked else set()
    )
    restore = [p for p in tracked if p in in_start]
    added = [p for p in tracked if p not in in_start]
    if restore:
        git("restore", f"--source={start}", "--worktree", "--", *restore)
        git("reset", "-q", "HEAD", "--", *restore)
    if added:
        git("rm", "-q", "--cached", "--ignore-unmatch", "--", *added)
        for rel in added:
            (ROOT / rel).unlink(missing_ok=True)
    for rel in added_untracked:
        target = ROOT / rel
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink(missing_ok=True)

    entry = {
        "attempt": n,
        "round": args.round,
        "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "saved": str(adir.relative_to(ROOT)),
        "restored": tracked,
        "removed": added_untracked,
        "brief": str((fdir / f"round-{args.round}" / "rebuild.md").relative_to(ROOT)),
        "learned_checks": [
            c.get("name") for c in read_json(fdir / LEARNED_CHECKS_NAME, default=[]) or []
        ],
    }
    write_json(fdir / REBUILDS_NAME, [*done, entry])
    print(
        f"作り直し {n} 回目: 追跡 {len(tracked)} ファイルを開始時点に戻し、未追跡 {len(added_untracked)} 個を消しました"
        f"（前の試みは {adir.relative_to(ROOT)}）"
    )
    return 0


# ---- 比較実験用の集計 ------------------------------------------------------------


def _usage_of(obj: Any) -> tuple[int, float]:
    if not isinstance(obj, dict):
        return 0, 0.0
    usage = obj.get("usage") or {}
    out = usage.get("output_tokens", 0) if isinstance(usage, dict) else 0
    cost = obj.get("total_cost_usd", 0.0)
    return int(out or 0), float(cost or 0.0)


def usage_summary(fdir: Path) -> dict[str, Any]:
    """実装役（logs/*.jsonl の result 行）とレビュー役（round-*/*.raw.json）の出力トークンと費用。

    ループを回している側のセッションの消費は含まない（.loop に残らないため）。
    """
    rows: dict[str, dict[str, float]] = {}

    def add(role: str, out: int, cost: float) -> None:
        r = rows.setdefault(role, {"calls": 0, "output_tokens": 0, "cost_usd": 0.0})
        r["calls"] += 1
        r["output_tokens"] += out
        r["cost_usd"] = round(r["cost_usd"] + cost, 4)

    for log in sorted((fdir / "logs").glob("*.jsonl")):
        role = "fix" if log.name.startswith("fix-") else "implement"
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict) and obj.get("type") == "result":
                add(role, *_usage_of(obj))
    for raw in sorted(fdir.glob("round-*/*.raw.json")):
        try:
            obj = json.loads(raw.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        add("review", *_usage_of(obj))
    verdicts = [read_json(d / "verdict.json") for d in sorted(fdir.glob("round-*"))]
    verdicts = [v for v in verdicts if isinstance(v, dict)]
    total_out = sum(int(r["output_tokens"]) for r in rows.values())
    total_cost = round(sum(float(r["cost_usd"]) for r in rows.values()), 4)
    return {
        "feature": fdir.name,
        "decision": verdicts[-1]["decision"] if verdicts else None,
        "rounds": len(verdicts),
        "rebuilds": len(read_json(fdir / REBUILDS_NAME, default=[]) or []),
        "learned_checks": len(read_json(fdir / LEARNED_CHECKS_NAME, default=[]) or []),
        "roles": rows,
        "output_tokens": total_out,
        "cost_usd": total_cost,
    }


def cmd_usage(args: argparse.Namespace) -> int:
    if args.feature:
        fdir = feature_dir(args.feature)
    else:
        fdir = feature_dir(_spec_dir().name)
    if not fdir.exists():
        print(f"{fdir} がありません")
        return 1
    print(json.dumps(usage_summary(fdir), ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start")
    s.add_argument("spec_dir")
    s.add_argument("--resume", action="store_true", help="前回の実行の続き（開始時点の記録を使う）")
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
    sub.add_parser("plugin-args").set_defaults(fn=cmd_plugin_args)
    sub.add_parser("check-agents").set_defaults(fn=cmd_check_agents)
    sub.add_parser("rebuilds-left").set_defaults(fn=cmd_rebuilds_left)
    s = sub.add_parser("usage")
    s.add_argument("feature", nargs="?")
    s.set_defaults(fn=cmd_usage)
    s = sub.add_parser("rebuild")
    s.add_argument("--round", type=int, required=True)
    s.set_defaults(fn=cmd_rebuild)
    args = ap.parse_args(argv)
    rc: int = args.fn(args)
    return rc


if __name__ == "__main__":
    sys.exit(main())
