"""観点別レビューの結果を集めて、次に何をするかを機械的に決める（判定役）。

  best-loop judge --feature 001-rate-limiter --round 2

入力  .loop/<feature>/round-N/<観点>.json   レビュー役の出力（schemas/review.schema.json）
      .loop/<feature>/round-N/changed-files.txt  base からの変更ファイル（範囲の判定に使う）
      .loop/<feature>/round-(N-1)/verdict.json, responses.json  前ラウンドの判定と実装役の返答
出力  .loop/<feature>/round-N/verdict.json, to-fix.json, summary.md
終了コード  0 = PASS（PR へ） / 10 = FIX（実装役に戻す） / 20 = ESCALATE（人に回す）

止まる条件はすべてここにある。レビュー役（LLM）には終わりを決めさせない。
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loop.common import (
    feature_dir,
    load_config,
    load_state,
    parse_phases,
    read_json,
    resolve_spec_dir,
    review_settings,
    write_json,
)

PASS, FIX, ESCALATE = "PASS", "FIX", "ESCALATE"
EXIT = {PASS: 0, FIX: 10, ESCALATE: 20}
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
        waiver = next((w for w in waivers or [] if same_issue(w, f)), None)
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
        if SEVERITIES.index(f.severity) < SEVERITIES.index(dup.severity):
            dup.severity = f.severity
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


def judge(
    round_no: int,
    findings: list[Finding],
    errors: list[str],
    prev_verdict: dict[str, Any] | None,
    prev_responses: list[dict[str, Any]],
    history_counts: list[int],
    max_rounds: int,
    pending: list[str] | None = None,
) -> tuple[str, list[str]]:
    """判定本体。理由は人が読む日本語で返す。"""
    reasons: list[str] = []
    if errors:
        return ESCALATE, ["レビュー結果が欠けているので安全側で人に回します: " + "; ".join(errors)]

    prev_blocking = (prev_verdict or {}).get("blocking", [])
    disputed = {r.get("finding") for r in prev_responses if r.get("action") == "disputed"}
    blocking = [f for f in findings if f.blocking]
    for f in blocking:
        prev = next((p for p in prev_blocking if same_issue(p, f)), None)
        if prev is None:
            continue
        f.streak = int(prev.get("streak", 1)) + 1
        if prev.get("key") in disputed:
            reasons.append(
                f"意見が割れた: 実装役が反論した指摘をレビュー役が再提出（{f.key} ← {prev['key']}: {f.title}）"
            )
        if f.streak >= STUCK_STREAK:
            reasons.append(
                f"詰まった: 同じ重大指摘が {f.streak} ラウンド続いた（{f.key}: {f.title}）"
            )

    if not blocking:
        if pending:
            return ESCALATE, [
                "重大な指摘はゼロですが tasks.md に未完了のタスクが残っています"
                "（フェーズが飛ばされていないか確認してください）: " + "; ".join(pending[:10])
            ]
        return PASS, ["重大（blocker/major）な指摘がゼロ"]
    if reasons:
        return ESCALATE, reasons
    counts = [*history_counts, len(blocking)]
    if len(counts) >= 3 and counts[-3] > 0 and counts[-1] >= counts[-2] >= counts[-3]:
        return ESCALATE, [f"減らない: 重大指摘の数が {counts[-3:]} と減っていない"]
    if round_no >= max_rounds:
        return ESCALATE, [f"上限: {max_rounds} ラウンド目でも重大指摘が {len(blocking)} 件残った"]
    return FIX, [f"重大指摘 {len(blocking)} 件を実装役に戻す（{round_no}/{max_rounds} ラウンド）"]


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
    ap.add_argument("--max-rounds", type=int, help=f"省略時は設定、なければ {DEFAULT_MAX_ROUNDS}")
    args = ap.parse_args(argv)
    cfg_perspectives, cfg_max, _ = review_settings(load_config(required=False))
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
    history = [
        len((read_json(base / f"round-{i}" / "verdict.json") or {}).get("blocking", []))
        for i in range(1, args.round)
    ]
    decision, reasons = judge(
        args.round,
        findings,
        errors,
        prev_verdict,
        prev_responses,
        history,
        args.max_rounds,
        pending_tasks(spec_dir),
    )

    blocking = [asdict(f) for f in findings if f.blocking]
    write_json(
        round_dir / "verdict.json",
        {
            "feature": args.feature,
            "round": args.round,
            "decision": decision,
            "reasons": reasons,
            "blocking": blocking,
            "others": [asdict(f) for f in findings if not f.blocking],
        },
    )
    write_json(round_dir / "to-fix.json", blocking if decision == FIX else [])
    text = summary_md(args.feature, args.round, decision, reasons, findings)
    (round_dir / "summary.md").write_text(text, encoding="utf-8")
    print(text)
    return EXIT[decision]


if __name__ == "__main__":
    sys.exit(main())
