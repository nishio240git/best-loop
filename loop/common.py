"""パイプラインの各スクリプトで共有する小さな道具。"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
LOOP_DIR = ROOT / ".loop"
STATE_FILE = LOOP_DIR / "state.json"
APPROVAL_NAME = "approval.json"
SPEC_FILES = ("spec.md", "plan.md", "tasks.md")


def git(*args: str, check: bool = True) -> str:
    """リポジトリ直下で git を実行して標準出力を返す。"""
    proc = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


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
    """機械が書く作業記録（ゲート結果、レビュー結果）の置き場。git には入れない。"""
    return LOOP_DIR / feature


def approval_commit(spec_dir: Path) -> str | None:
    """approval.json を最後にコミットしたコミット = 実装の起点（base）。"""
    rel = (spec_dir / APPROVAL_NAME).resolve().relative_to(ROOT)
    out = git("log", "-1", "--format=%H", "--", str(rel), check=False).strip()
    return out or None


def changed_files(base: str) -> list[str]:
    """base から作業ツリーまでに変わったファイル（未追跡を含む、削除は除く）。"""
    tracked = git("diff", "--name-only", "--diff-filter=d", base).splitlines()
    untracked = git("ls-files", "--others", "--exclude-standard").splitlines()
    return sorted({p for p in tracked + untracked if p})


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
