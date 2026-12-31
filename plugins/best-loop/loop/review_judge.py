"""観点別レビューの結果を集めて、次に何をするかを機械的に決める（判定役）。

  best-loop judge --feature 001-rate-limiter --round 2

入力  .loop/<feature>/round-N/<観点>.json   レビュー役の出力（schemas/review.schema.json）
      .loop/<feature>/round-N/changed-files.txt  base からの変更ファイル（範囲の判定に使う）
      .loop/<feature>/round-(N-1)/verdict.json, responses.json  前ラウンドの判定と実装役の返答
出力  .loop/<feature>/round-N/verdict.json, to-fix.json, to-fix.md, summary.md
      （REBUILD のとき round-N/rebuild.md、機械チェックに昇格した指摘は .loop/<feature>/learned-checks.json）
終了コード  0 = PASS（PR へ） / 10 = FIX（実装役に戻す） / 20 = ESCALATE（人に回す）
            30 = REBUILD（修理をやめ、承認時点から作り直す）

止まる条件はすべてここにある。レビュー役（LLM）には終わりを決めさせない。

同じ指摘が直らないときの3つの手（公知の研究に基づく。docs/pipeline.md）:
  1. 同じ重大指摘が続いたら、指摘に付いた check（問題が残る間は落ちるコマンド）を機械チェックに昇格する
  2. 指摘には場所（locations）と直し方（fix）を書かせ、実装役には to-fix.md として渡す
  3. 修理が続けて効かなければ、修理をやめて承認時点から作り直す（REBUILD）
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loop.common import (
    LEARNED_CHECKS_NAME,
    REBUILDS_NAME,
    ROOT,
    LoopPolicy,
    feature_dir,
    load_config,
    load_state,
    loop_policy,
    parse_phases,
    read_json,
    resolve_spec_dir,
    review_settings,
    write_json,
)

PASS, FIX, ESCALATE, REBUILD = "PASS", "FIX", "ESCALATE", "REBUILD"
EXIT = {PASS: 0, FIX: 10, ESCALATE: 20, REBUILD: 30}
CHECK_TIMEOUT = 120  # 指摘の check を昇格前に試すときの上限（秒）
BLOCKING = ("blocker", "major")
SEVERITIES = ("blocker", "major", "minor", "nit")
DEFAULT_MAX_ROUNDS = 3
STUCK_STREAK = 3  # 同じ重大指摘が何ラウンド続いたら「詰まった」とみなすか
SIMILARITY = 0.55  # 同じ指摘とみなすタイトルの近さ（0〜1）


@dataclass
class Finding:
    perspective: str
    severity: str
    file: str
    line: int | None
    title: str
    evidence: str
    suggestion: str = ""
    key: str = ""
    status: str = "open"  # open / deferred / out_of_scope / downgraded / waived
    notes: list[str] = field(default_factory=list)
    streak: int = 1
    also_from: list[str] = field(default_factory=list)
    # 場所と直し方（実装役への受け渡しを構造化する）
    locations: list[dict[str, Any]] = field(default_factory=list)
    fix: str = ""
    # 前ラウンドの同じ指摘の key（レビュー役が明示する。タイトルの近さより確か）
    repeats: str = ""
    # 問題が残っている間は終了コードが 0 以外になるシェルコマンド（機械チェックへの昇格用）
    check: str = ""
    also_keys: list[str] = field(default_factory=list)
    prev_key: str = ""

    @property
    def blocking(self) -> bool:
        return self.status == "open" and self.severity in BLOCKING


def _norm(title: str) -> str:
    return re.sub(r"[\s\W_]+", "", title.lower())


def same_issue(a: dict[str, Any] | Finding, b: dict[str, Any] | Finding) -> bool:
    """ファイルが同じで、タイトルが十分近ければ同じ指摘とみなす（言い換えに強くするため緩め）。"""

    def get(x: dict[str, Any] | Finding, k: str) -> Any:
        return x.get(k) if isinstance(x, dict) else getattr(x, k)

    if get(a, "file") != get(b, "file"):
        return False
    ratio = difflib.SequenceMatcher(None, _norm(get(a, "title")), _norm(get(b, "title"))).ratio()
    return ratio >= SIMILARITY


def waiver_matches(w: dict[str, Any], f: Finding) -> bool:
    """人が受け入れた指摘（waivers.json）に当たるか。key が同じか、ファイルと（空白・記号を除いた）タイトルが
    まったく同じときだけ。タイトルの近さで当てると、別の重大指摘まで黙って受け入れてしまうため。"""
    if w.get("key") and w.get("key") == f.key:
        return True
    return (
        bool(w.get("title"))
        and w.get("file") == f.file
        and _norm(str(w["title"])) == _norm(f.title)
    )


def continues(prev: dict[str, Any], f: Finding) -> bool:
    """f は前ラウンドの重大指摘 prev の続きか。レビュー役が repeats で明示していればそれを優先する。"""
    if f.repeats:
        keys = {prev.get("key"), *(prev.get("also_keys") or [])}
        if f.repeats in keys:
            return True
    return same_issue(prev, f)


def _locations(raw: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for loc in raw if isinstance(raw, list) else []:
        if not isinstance(loc, dict) or not str(loc.get("file") or "").strip():
            continue
        item: dict[str, Any] = {"file": str(loc["file"]).strip()}
        for k in ("line", "end_line"):
            if isinstance(loc.get(k), int):
                item[k] = loc[k]
        out.append(item)
    return out


def load_round(round_dir: Path, perspectives: list[str]) -> tuple[list[Finding], list[str]]:
    """レビュー役の出力を読む。読めない観点はエラーとして返す（黙って飛ばさない）。"""
    findings: list[Finding] = []
    errors: list[str] = []
    for p in perspectives:
        path = round_dir / f"{p}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            items = data["findings"]
            if not isinstance(items, list):
                raise ValueError("findings が配列ではない")
        except (OSError, ValueError, KeyError, TypeError) as e:
            errors.append(f"{p}: {path.name} を読めません（{e}）")
            continue
        for i, raw in enumerate(items, 1):
            sev = str(raw.get("severity", "minor")).lower()
            findings.append(
                Finding(
                    perspective=p,
                    severity=sev if sev in SEVERITIES else "minor",
                    file=str(raw.get("file") or "").strip(),
                    line=raw.get("line") if isinstance(raw.get("line"), int) else None,
                    title=str(raw.get("title") or "").strip(),
                    evidence=str(raw.get("evidence") or "").strip(),
                    suggestion=str(raw.get("suggestion") or "").strip(),
                    key=f"R{round_dir.name.split('-')[-1]}-{p}-{i}",
                    locations=_locations(raw.get("locations")),
                    fix=str(raw.get("fix") or raw.get("suggestion") or "").strip(),
                    repeats=str(raw.get("repeats") or "").strip(),
                    check=str(raw.get("check") or "").strip(),
                )
            )
    return findings, errors


def classify(
    findings: list[Finding], changed: set[str], waivers: list[dict[str, Any]] | None = None
) -> list[Finding]:
    """根拠のない重大指摘は降格、差分の外は範囲外、軽い指摘は持ち越し、人が受け入れた指摘は除外。
    重複はまとめる。"""
    kept: list[Finding] = []
    for f in findings:
        waiver = next((w for w in waivers or [] if waiver_matches(w, f)), None)
        if waiver is not None:
            f.status = "waived"
            f.notes.append(
                f"人が受け入れ済み（{waiver.get('by', '?')}: {waiver.get('reason', '')}）"
            )
        elif f.severity in BLOCKING and (not f.evidence or not f.file):
            f.notes.append(f"{f.severity} だが根拠（evidence/file）がないので minor に降格")
            f.severity = "minor"
            f.status = "downgraded"
        elif f.file and f.file not in changed:
            f.status = "out_of_scope"
            f.notes.append("今回の変更の外なので別件として記録のみ")
        elif f.severity not in BLOCKING:
            f.status = "deferred"
        dup = next((k for k in kept if k.status == f.status and same_issue(k, f)), None)
        if dup is None:
            kept.append(f)
            continue
        dup.also_from.append(f.perspective)
        dup.also_keys.append(f.key)
        for attr in ("fix", "check", "repeats"):
            if not getattr(dup, attr) and getattr(f, attr):
                setattr(dup, attr, getattr(f, attr))
        dup.locations += [loc for loc in f.locations if loc not in dup.locations]
        if SEVERITIES.index(f.severity) < SEVERITIES.index(dup.severity):
            dup.severity = f.severity
    for f in kept:
        if f.blocking and not f.fix:
            f.notes.append("直し方（fix）が書かれていない")
    return kept


def pending_tasks(spec_dir: Path | None) -> list[str]:
    """tasks.md の、フェーズを問わない未完了タスク（全フェーズぶん）。

    best-loop run はフェーズごとに実装役を呼ぶが、それが何らかの理由で一部のフェーズを
    飛ばしても（例: run.sh のバグ、実装役の早期終了）、機械チェックの phase-done は
    呼ばれた範囲しか見ない。最終判定でここを見ることで、飛ばしに気づかず PASS するのを防ぐ。
    """
    if spec_dir is None:
        return []
    tasks_md = spec_dir / "tasks.md"
    if not tasks_md.exists():
        return []
    phases = parse_phases(tasks_md.read_text(encoding="utf-8"))
    return [t.text for p in phases for t in p.open_tasks]


def link_streaks(findings: list[Finding], prev_verdict: dict[str, Any] | None) -> None:
    """前ラウンドの重大指摘と結び、何ラウンド続いているか（streak）を数える。"""
    prev_blocking = (prev_verdict or {}).get("blocking", [])
    for f in findings:
        if not f.blocking:
            continue
        prev = next((p for p in prev_blocking if continues(p, f)), None)
        if prev is None:
            continue
        f.streak = int(prev.get("streak", 1)) + 1
        f.prev_key = str(prev.get("key", ""))


def judge(
    round_no: int,
    findings: list[Finding],
    errors: list[str],
    prev_verdict: dict[str, Any] | None,
    prev_responses: list[dict[str, Any]],
    history_counts: list[int],
    max_rounds: int,
    pending: list[str] | None = None,
    *,
    rebuild_after: int = LoopPolicy.rebuild_after,
    rebuilds_left: int = 0,
) -> tuple[str, list[str]]:
    """判定本体。理由は人が読む日本語で返す。

    rebuilds_left が 1 以上で、同じ重大指摘が rebuild_after + 1 ラウンド続いた（修理が rebuild_after 回
    効かなかった）ら REBUILD。作り直しを使い切っていれば、従来どおり STUCK_STREAK で ESCALATE。
    """
    reasons: list[str] = []
    if errors:
        return ESCALATE, ["レビュー結果が欠けているので安全側で人に回します: " + "; ".join(errors)]

    link_streaks(findings, prev_verdict)
    prev_blocking = (prev_verdict or {}).get("blocking", [])
    disputed = {r.get("finding") for r in prev_responses if r.get("action") == "disputed"}
    blocking = [f for f in findings if f.blocking]
    stuck: list[Finding] = []
    for f in blocking:
        prev = next((p for p in prev_blocking if p.get("key") == f.prev_key), None)
        if prev is None:
            continue
        if prev.get("key") in disputed:
            reasons.append(
                f"意見が割れた: 実装役が反論した指摘をレビュー役が再提出（{f.key} ← {prev['key']}: {f.title}）"
            )
        if f.streak >= STUCK_STREAK:
            stuck.append(f)

    if not blocking:
        if pending:
            return ESCALATE, [
                "重大な指摘はゼロですが tasks.md に未完了のタスクが残っています"
                "（フェーズが飛ばされていないか確認してください）: " + "; ".join(pending[:10])
            ]
        return PASS, ["重大（blocker/major）な指摘がゼロ"]
    if reasons:
        return ESCALATE, reasons
    if rebuilds_left > 0:
        repeat = [f for f in blocking if f.streak >= rebuild_after + 1]
        if repeat:
            return REBUILD, [
                f"作り直し: 同じ重大指摘が {f.streak} ラウンド続いた（修理 {f.streak - 1} 回で直らない）"
                f"ので修理をやめ、承認時点から実装し直す（{f.key}: {f.title}）"
                for f in repeat
            ]
    if stuck:
        return ESCALATE, [
            f"詰まった: 同じ重大指摘が {f.streak} ラウンド続いた（{f.key}: {f.title}）"
            for f in stuck
        ]
    counts = [*history_counts, len(blocking)]
    if len(counts) >= 3 and counts[-3] > 0 and counts[-1] >= counts[-2] >= counts[-3]:
        return ESCALATE, [f"減らない: 重大指摘の数が {counts[-3:]} と減っていない"]
    if round_no >= max_rounds:
        return ESCALATE, [f"上限: {max_rounds} ラウンド目でも重大指摘が {len(blocking)} 件残った"]
    return FIX, [f"重大指摘 {len(blocking)} 件を実装役に戻す（{round_no}/{max_rounds} ラウンド）"]


# ---- 1. 指摘を機械チェックにする ---------------------------------------------


# check に使ってはいけないもの（書き換え・削除・ネットワーク・承認・ループの記録への手出し）
_UNSAFE_CHECK = re.compile(
    r"(>(?!&)|\b(rm|mv|cp|tee|truncate|dd|ln|unlink|chmod|chown|curl|wget|ssh|scp|nc|git\s+(push|commit|"
    r"checkout|restore|reset|stash|clean|rebase|merge|apply))\b|\bsed\b[^|;&\n]*\s-i|open\(|write_text|"
    r"\.loop\b|approve|\beval\b|\bexec\b)"
)


def unsafe_check(cmd: str) -> str:
    """check に使えない理由（使えるなら空文字）。check は「読むだけ」のコマンドに限る。"""
    if _UNSAFE_CHECK.search(cmd):
        return "書き換え・削除・ネットワーク・承認・ループの記録に触れる check は使えない"
    proc = subprocess.run(["bash", "-n", "-c", cmd], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return "check がシェルとして読めない"
    return ""


def run_check(cmd: str, timeout: int = CHECK_TIMEOUT) -> tuple[int, str]:
    """指摘の check をプロジェクト直下で実行する。0 = 問題なし、それ以外 = 問題が残っている。"""
    env = dict(os.environ, BEST_LOOP_PROJECT=str(ROOT))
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
        return 124, f"{timeout} 秒で終わらなかった"
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def promote_checks(
    feature: str, round_no: int, findings: list[Finding], policy: LoopPolicy
) -> list[dict[str, Any]]:
    """同じ重大指摘が promote_after ラウンド続き、check が付いていれば、機械チェックに昇格する。

    昇格するのは「いま実行して落ちる」（= 問題を再現する）check だけ。通ってしまう check は
    問題を捉えていないので昇格しない。昇格したものは learned-checks.json に足され、
    以後 best-loop gates（Stop hook を含む）が毎回回す。
    """
    if not policy.learned_checks:
        return []
    path = feature_dir(feature) / LEARNED_CHECKS_NAME
    learned: list[dict[str, Any]] = read_json(path, default=[]) or []
    known = {str(c.get("run")) for c in learned}
    added: list[dict[str, Any]] = []
    for f in findings:
        if not f.blocking or f.streak < policy.promote_after:
            continue
        if not f.check:
            f.notes.append(f"{f.streak} ラウンド続いたが check がないので機械チェックにできない")
            continue
        if f.check in known:
            f.notes.append("この check はすでに機械チェックになっている")
            continue
        why = unsafe_check(f.check)
        if why:
            f.notes.append(f"{why}ので機械チェックにしない")
            continue
        rc, out = run_check(f.check)
        if rc == 0:
            f.notes.append("check がいまの問題を再現しない（通ってしまう）ので機械チェックにしない")
            continue
        if rc == 124:
            f.notes.append(f"check が {CHECK_TIMEOUT} 秒で終わらないので機械チェックにしない")
            continue
        if rc == 2 or rc >= 126:
            # 2 = test/grep の使い方の誤りやファイルがない、126/127 = 実行できない、128 以上 = シグナル。
            # どれも「問題を再現した」のではなく check が壊れているので、昇格すると直しようのないゲートになる
            f.notes.append(f"check が終了コード {rc} で壊れているようなので機械チェックにしない")
            continue
        entry = {
            "name": f"learned-{f.key}",
            "run": f.check,
            "timeout": CHECK_TIMEOUT,
            "from": f.key,
            "round": round_no,
            "file": f.file,
            "title": f.title,
            "fix": f.fix,
            "first_output": "\n".join(out.splitlines()[-5:]),
        }
        learned.append(entry)
        known.add(f.check)
        added.append(entry)
        f.notes.append(f"機械チェック {entry['name']} に昇格（以後ゲートで毎回確かめる）")
    if added:
        write_json(path, learned)
    return added


# ---- 2. 実装役への受け渡し ----------------------------------------------------


def _loc_text(f: Finding | dict[str, Any]) -> list[str]:
    def get(k: str) -> Any:
        return f.get(k) if isinstance(f, dict) else getattr(f, k)

    locs = get("locations") or []
    if not locs:
        line = get("line")
        return [f"{get('file')}:{line}" if line else str(get("file"))]
    out = []
    for loc in locs:
        rng = loc.get("line")
        if rng and loc.get("end_line"):
            rng = f"{rng}-{loc['end_line']}"
        out.append(f"{loc['file']}:{rng}" if rng else str(loc["file"]))
    return out


def handoff_md(round_no: int, items: list[Finding], learned: list[dict[str, Any]]) -> str:
    """実装役に渡す、場所と直し方つきの指摘一覧（to-fix.md）。"""
    out = [f"# ラウンド{round_no} で直す重大指摘（{len(items)} 件）", ""]
    out += [
        "指摘ごとに、示された場所を直し、evidence の再現手順をもう一度実行して直ったことを確かめてください。",
        "直し方（fix）はレビュー役の提案です。より良い直し方があれば、それで構いません。",
        "",
    ]
    for f in items:
        out.append(f"## {f.key} [{f.severity}] {f.title}")
        out.append("")
        if f.streak > 1:
            out.append(
                f"- **{f.streak} ラウンド続いている指摘です**（前回 {f.prev_key}）。前回と同じ直し方を繰り返さないでください"
            )
        out.append("- 場所: " + ", ".join(f"`{x}`" for x in _loc_text(f)))
        out.append(f"- 問題の根拠: {f.evidence}")
        out.append(f"- 直し方: {f.fix or '（書かれていません。場所と根拠から判断してください）'}")
        if f.check:
            out.append(f"- 直ったかの機械チェック（終了コード 0 で直った）: `{f.check}`")
        out.append("")
    if learned:
        out += ["## いまゲートに入っている学んだチェック", ""]
        out += [f"- `{c['name']}`: `{c['run']}`（{c.get('title', '')}）" for c in learned]
        out.append("")
    return "\n".join(out)


def rebuild_md(round_no: int, stuck: list[Finding], responses: list[dict[str, Any]]) -> str:
    """作り直すときに実装役へ渡す、前の試みで直らなかったことのまとめ（rebuild.md）。"""
    said = {str(r.get("finding")): r for r in responses}
    out = [
        f"# 作り直し（ラウンド{round_no} の判定）",
        "",
        "前の実装では、次の重大指摘が修理を重ねても直りませんでした。前の実装を部分的に直すのではなく、",
        "仕様から組み立て直し、最初からこの指摘が出ない形にしてください。",
        "",
    ]
    for f in stuck:
        out.append(f"## {f.title}（{f.streak} ラウンド続いた）")
        out.append("")
        out.append("- 場所（前の実装）: " + ", ".join(f"`{x}`" for x in _loc_text(f)))
        out.append(f"- 問題の根拠: {f.evidence}")
        out.append(f"- 直し方の提案: {f.fix or '（なし）'}")
        if f.check:
            out.append(f"- 機械チェック（終了コード 0 で直った）: `{f.check}`")
        r = said.get(f.prev_key)
        if r:
            out.append(f"- 前回の実装役の返答: {r.get('action')}（{r.get('reason', '')}）")
        out.append("")
    return "\n".join(out)


def summary_md(
    feature: str, round_no: int, decision: str, reasons: list[str], fs: list[Finding]
) -> str:
    out = [f"# レビュー判定 {feature} ラウンド{round_no}: **{decision}**", ""]
    out += [f"- {r}" for r in reasons] + [""]
    groups = [
        ("直すもの（重大）", [f for f in fs if f.blocking]),
        ("持ち越し（軽微、PR に記載）", [f for f in fs if f.status in ("deferred", "downgraded")]),
        ("範囲外（別件）", [f for f in fs if f.status == "out_of_scope"]),
        ("人が受け入れた指摘", [f for f in fs if f.status == "waived"]),
    ]
    for title, items in groups:
        if not items:
            continue
        out.append(f"## {title}")
        for f in items:
            loc = f"{f.file}:{f.line}" if f.line else f.file
            who = "/".join([f.perspective, *f.also_from])
            out.append(f"- `{f.key}` [{f.severity}] ({who}) {loc} — {f.title}")
            if f.blocking and f.streak > 1:
                out.append(f"  - {f.streak} ラウンド続いている（前回 {f.prev_key}）")
            if f.notes:
                out.append(f"  - {'; '.join(f.notes)}")
        out.append("")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--feature", required=True)
    ap.add_argument("--round", type=int, required=True)
    ap.add_argument(
        "--spec-dir", help="specs/NNN-xxx（省略時は .loop/state.json。tasks.md の完了確認に使う）"
    )
    ap.add_argument(
        "--perspectives", help="カンマ区切り（省略時は .best-loop/config.json の review）"
    )
    ap.add_argument(
        "--max-rounds",
        type=int,
        help=f"省略時は設定、なければ {DEFAULT_MAX_ROUNDS}。作り直しのたびに rounds_after_rebuild が足される",
    )
    args = ap.parse_args(argv)
    config = load_config(required=False)
    cfg_perspectives, cfg_max, _ = review_settings(config)
    policy = loop_policy(config)
    if args.perspectives is None:
        args.perspectives = ",".join(cfg_perspectives)
    if args.max_rounds is None:
        args.max_rounds = cfg_max
    state = load_state() or {}
    raw_spec_dir = args.spec_dir or state.get("spec_dir")
    spec_dir = resolve_spec_dir(raw_spec_dir) if raw_spec_dir else None

    base = feature_dir(args.feature)
    round_dir = base / f"round-{args.round}"
    perspectives = [p.strip() for p in args.perspectives.split(",") if p.strip()]
    changed_path = round_dir / "changed-files.txt"
    changed = (
        set(changed_path.read_text(encoding="utf-8").split()) if changed_path.exists() else set()
    )

    findings, errors = load_round(round_dir, perspectives)
    # 人がエスカレーションを見て「このままでよい」と決めた指摘（Claude は書けない）
    waivers = read_json(base / "waivers.json", default=[]) or []
    findings = classify(findings, changed, waivers)
    prev_dir = base / f"round-{args.round - 1}"
    prev_verdict = read_json(prev_dir / "verdict.json")
    prev_responses = read_json(prev_dir / "responses.json", default=[]) or []
    rebuilds = read_json(base / REBUILDS_NAME, default=[]) or []
    # 「減らない」の判定は、作り直したあとのラウンドだけで数える（作り直し前の数を引きずると、
    # 作り直したあとの最初の重大指摘で即 ESCALATE になり、足したラウンドが使われない）
    first = max([int(r.get("round", 0)) for r in rebuilds] or [0]) + 1
    history = [
        len((read_json(base / f"round-{i}" / "verdict.json") or {}).get("blocking", []))
        for i in range(first, args.round)
    ]
    max_rounds = args.max_rounds + policy.rounds_after_rebuild * len(rebuilds)
    decision, reasons = judge(
        args.round,
        findings,
        errors,
        prev_verdict,
        prev_responses,
        history,
        max_rounds,
        pending_tasks(spec_dir),
        rebuild_after=policy.rebuild_after,
        rebuilds_left=max(0, policy.max_rebuilds - len(rebuilds)),
    )
    promoted = (
        promote_checks(args.feature, args.round, findings, policy)
        if decision in (FIX, REBUILD)
        else []
    )
    learned = read_json(base / LEARNED_CHECKS_NAME, default=[]) or []

    blocking_f = [f for f in findings if f.blocking]
    blocking = [asdict(f) for f in blocking_f]
    write_json(
        round_dir / "verdict.json",
        {
            "feature": args.feature,
            "round": args.round,
            "decision": decision,
            "reasons": reasons,
            "blocking": blocking,
            "others": [asdict(f) for f in findings if not f.blocking],
            "promoted_checks": [c["name"] for c in promoted],
            "rebuilds_before": len(rebuilds),
            "max_rounds": max_rounds,
        },
    )
    write_json(round_dir / "to-fix.json", blocking if decision == FIX else [])
    (round_dir / "to-fix.md").write_text(
        handoff_md(args.round, blocking_f, learned) if decision == FIX else "", encoding="utf-8"
    )
    if decision == REBUILD:
        repeat = [f for f in blocking_f if f.streak >= policy.rebuild_after + 1]
        (round_dir / "rebuild.md").write_text(
            rebuild_md(args.round, repeat, prev_responses), encoding="utf-8"
        )
    text = summary_md(args.feature, args.round, decision, reasons, findings)
    if promoted:
        text += (
            "\n## 機械チェックに昇格した指摘\n\n"
            + "\n".join(f"- `{c['name']}`: `{c['run']}`" for c in promoted)
            + "\n"
        )
    (round_dir / "summary.md").write_text(text, encoding="utf-8")
    print(text)
    return EXIT[decision]


if __name__ == "__main__":
    sys.exit(main())
