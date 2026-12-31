"""パイプラインの各スクリプトで共有する小さな道具。

このパッケージはプラグイン（plugins/best-loop）の中にあり、差し込まれた側のリポジトリ
（プロジェクト）で動く。プロジェクトの場所は次の順で決める:

  1. 環境変数 BEST_LOOP_PROJECT
  2. 環境変数 CLAUDE_PROJECT_DIR（hook から呼ばれたとき）
  3. いまのディレクトリを含む git リポジトリの直下
  4. いまのディレクトリ

リポジトリごとに違うもの（回すチェック、守るファイル、成績の測り方、レビュー観点）は
プロジェクトの .best-loop/config.json に書く。
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
APPROVAL_NAME = "approval.json"
SPEC_FILES = ("spec.md", "plan.md", "tasks.md")
CONFIG_REL = ".best-loop/config.json"
# 承認後にエージェントが変えてはいけないもの（設定でさらに足せる）
BUILTIN_FROZEN = (".best-loop/*", ".claude/settings.json")
DEFAULT_PERSPECTIVES = ("spec", "safety", "realtime", "maintainability")
# 判定役が書き、エージェントには変えさせない作業記録（.loop/<feature>/ の下）
LEARNED_CHECKS_NAME = "learned-checks.json"
REBUILDS_NAME = "rebuilds.json"
LOOP_PROTECTED = (
    f".loop/*/{LEARNED_CHECKS_NAME}",
    f".loop/*/{REBUILDS_NAME}",
    ".loop/*/waivers.json",
    ".loop/*/start.json",
)


def _find_root() -> Path:
    for var in ("BEST_LOOP_PROJECT", "CLAUDE_PROJECT_DIR"):
        if os.environ.get(var):
            return Path(os.environ[var]).resolve()
    proc = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False
    )
    if proc.returncode == 0 and proc.stdout.strip():
        return Path(proc.stdout.strip()).resolve()
    return Path.cwd().resolve()


ROOT = _find_root()
LOOP_DIR = ROOT / ".loop"
STATE_FILE = LOOP_DIR / "state.json"
CONFIG_FILE = ROOT / CONFIG_REL


class ConfigError(Exception):
    pass


def load_config(required: bool = True) -> dict[str, Any]:
    """プロジェクトの .best-loop/config.json。なければ（required のとき）ConfigError。"""
    if not CONFIG_FILE.exists():
        if required:
            raise ConfigError(
                f"{CONFIG_FILE} がありません。best-loop init で雛形を作り、回すチェックを書いてください。"
            )
        return {}
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ConfigError(f"{CONFIG_FILE} が JSON として読めません: {e}") from e
    if not isinstance(data, dict):
        raise ConfigError(f"{CONFIG_FILE} はオブジェクトにしてください")
    return data


def review_settings(config: dict[str, Any]) -> tuple[list[str], int, list[str]]:
    """(観点, 上限ラウンド, レビュー役に読ませる追加のファイル)。"""
    review = config.get("review") or {}
    perspectives = [str(p) for p in review.get("perspectives", DEFAULT_PERSPECTIVES)]
    return (
        perspectives,
        int(review.get("max_rounds", 3)),
        [str(c) for c in review.get("context", [])],
    )


@dataclass
class LoopPolicy:
    """同じ指摘が直らないときの扱い（.best-loop/config.json の review と環境変数で決まる）。

    promote_after        同じ重大指摘が何ラウンド続いたら、指摘の check を機械チェックに昇格するか
    rebuild_after        修理（FIX）が何回続けて効かなかったら、修理をやめて作り直すか
                         （同じ重大指摘が rebuild_after + 1 ラウンド続いたら作り直す）
    max_rebuilds         作り直しの上限（使い切ったら人に回す）。0 で作り直さない（以前の動き）
    rounds_after_rebuild 作り直しのたびに足すレビューの上限ラウンド
    learned_checks       指摘の check を機械チェックに昇格するか
    dirty_start          開始時に、承認時点から変わったファイル（別の仕様の未コミットの変更など）が
                         あったときの扱い。stop = 始めない（既定） / exclude = 開始時点の状態を記録し、
                         レビューにはそこからの変更だけを渡す
    """

    promote_after: int = 2
    rebuild_after: int = 2
    max_rebuilds: int = 1
    rounds_after_rebuild: int = 2
    learned_checks: bool = True
    dirty_start: str = "stop"


def _env_int(name: str) -> int | None:
    v = os.environ.get(name, "").strip()
    return int(v) if v else None


def loop_policy(config: dict[str, Any]) -> LoopPolicy:
    """設定の review.* を読み、比較実験用の環境変数（LOOP_MAX_REBUILDS、LOOP_LEARNED_CHECKS）で上書きする。

    設定ファイルは承認時点で凍結されるので、同じ仕様で条件だけ変えて比べたいときは環境変数を使う。
    """
    review = config.get("review") or {}
    d = LoopPolicy()
    policy = LoopPolicy(
        promote_after=max(1, int(review.get("promote_after", d.promote_after))),
        rebuild_after=max(1, int(review.get("rebuild_after", d.rebuild_after))),
        max_rebuilds=max(0, int(review.get("max_rebuilds", d.max_rebuilds))),
        rounds_after_rebuild=max(
            1, int(review.get("rounds_after_rebuild", d.rounds_after_rebuild))
        ),
        learned_checks=bool(review.get("learned_checks", d.learned_checks)),
        dirty_start=str(review.get("dirty_start", d.dirty_start)),
    )
    env_dirty = os.environ.get("LOOP_DIRTY_START", "").strip()
    if env_dirty:
        policy.dirty_start = env_dirty
    env_rebuilds = _env_int("LOOP_MAX_REBUILDS")
    if env_rebuilds is not None:
        policy.max_rebuilds = max(0, env_rebuilds)
    if os.environ.get("LOOP_LEARNED_CHECKS", "").strip() in ("0", "false", "off"):
        policy.learned_checks = False
    return policy


def git(*args: str, check: bool = True) -> str:
    """プロジェクト直下で git を実行して標準出力を返す。"""
    proc = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def git_paths(*args: str, check: bool = False) -> list[str]:
    """パスを返す git コマンドを -z 付きで実行し、パスの一覧を返す。

    空白・日本語のファイル名でも正しく扱うため（既定の core.quotePath だと日本語は
    "\\346..." と引用されて一致しなくなる）。diff はリネームを検出させない（旧名を見落とさないため）。
    """
    extra = ["--no-renames"] if args and args[0] == "diff" else []
    proc = subprocess.run(
        ["git", "-c", "core.quotepath=false", args[0], *extra, "-z", *args[1:]],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return [p for p in proc.stdout.split("\0") if p]


def read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_state() -> dict[str, Any] | None:
    state = read_json(STATE_FILE)
    return state if isinstance(state, dict) else None


def feature_name(spec_dir: Path) -> str:
    return spec_dir.resolve().name


def feature_dir(feature: str) -> Path:
    """機械が書く作業記録（ゲート結果、レビュー結果、成績）の置き場。git には入れない。"""
    return LOOP_DIR / feature


def resolve_spec_dir(spec_dir: str | Path) -> Path:
    p = Path(spec_dir)
    return (p if p.is_absolute() else ROOT / p).resolve()


def approval_commit(spec_dir: Path) -> str | None:
    """approval.json を最後にコミットしたコミット = 実装の起点（base）。"""
    rel = (spec_dir / APPROVAL_NAME).resolve().relative_to(ROOT)
    out = git("log", "-1", "--format=%H", "--", str(rel), check=False).strip()
    return out or None


def changed_files(base: str | None, include_deleted: bool = False) -> list[str]:
    """base（なければ HEAD）から作業ツリーまでに変わったファイル（未追跡を含む）。"""
    flt = [] if include_deleted else ["--diff-filter=d"]
    tracked = git_paths("diff", "--name-only", *flt, base or "HEAD")
    untracked = git_paths("ls-files", "--others", "--exclude-standard")
    return sorted({p for p in tracked + untracked if p and not p.startswith(".loop/")})


def match_any(path: str, patterns: list[str] | tuple[str, ...]) -> bool:
    """fnmatch 形式（* は / もまたぐ）。'dir/' のように / で終わるものはその下すべて。"""
    for pat in patterns:
        if pat.endswith("/"):
            pat += "*"
        if fnmatch.fnmatchcase(path, pat):
            return True
    return False


# ---- tasks.md -------------------------------------------------------------

_CHECKBOX = re.compile(r"^(\s*-\s*)\[[ xX]\]")
_TASK = re.compile(r"^\s*-\s*\[(?P<mark>[ xX])\]\s*(?P<body>.*)$")
_PHASE = re.compile(r"^##\s+(?P<title>.+?)\s*$")


def normalize_checkboxes(text: str) -> str:
    """チェックの有無だけを消した tasks.md（承認後に変えてよいのはチェックだけ）。"""
    return "\n".join(_CHECKBOX.sub(r"\1[ ]", line) for line in text.splitlines())


@dataclass
class Task:
    done: bool
    text: str


@dataclass
class Phase:
    title: str
    tasks: list[Task]

    @property
    def open_tasks(self) -> list[Task]:
        return [t for t in self.tasks if not t.done]


def parse_phases(tasks_md: str) -> list[Phase]:
    """'## Phase N: ...' 見出しごとにタスクをまとめる。タスクのない見出しは捨てる。"""
    phases: list[Phase] = []
    current: Phase | None = None
    for line in tasks_md.splitlines():
        m = _PHASE.match(line)
        if m:
            current = Phase(m.group("title"), [])
            phases.append(current)
            continue
        t = _TASK.match(line)
        if t and current is not None:
            current.tasks.append(Task(t.group("mark") != " ", t.group("body")))
    return [p for p in phases if p.tasks]


def find_phase(phases: list[Phase], key: str) -> Phase | None:
    """'Phase 3' のような前方一致で探す。"""
    for p in phases:
        if p.title == key or p.title.startswith((key + ":", key + " ")):
            return p
    return None
