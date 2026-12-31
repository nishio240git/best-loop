"""この仕様の実行で変わったもの（レビューの範囲）を決める。

レビュー役に渡す差分は「この仕様の実行を始めた時点（start）から今まで」の変更だけにする。
承認時点（base）から比べると、承認より前から作業ツリーにあった別の仕様の未コミットの変更や、
作業と関係のない未追跡ファイルまでレビューに入ってしまう（12/29 の基準値取りでは 004 のレビューに
002・003 の変更が混ざり、関係のない指摘が3ラウンド続いた可能性が高い）。

開始時点の記録（.loop/<feature>/start.json）:
  base            承認コミット
  head            開始時点の HEAD
  dirty           開始時点に base から変わっていた追跡ファイル（コミット済み・未コミットとも）
  start_commit    base に dirty の開始時点の中身を載せたスナップショット（refs/best-loop/start/<feature>）
  untracked_before  開始時点からあった未追跡ファイル（ディレクトリは末尾 / でまとめる）

dirty がない（ふつうの）ときは start_commit = base で、以前とまったく同じ差分になる。
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from loop.common import ROOT, feature_dir, git, git_paths, read_json, write_json

START_NAME = "start.json"
DIRTY_MODES = ("stop", "exclude")
_IDENTITY = {
    "GIT_AUTHOR_NAME": "best-loop",
    "GIT_AUTHOR_EMAIL": "best-loop@localhost",
    "GIT_COMMITTER_NAME": "best-loop",
    "GIT_COMMITTER_EMAIL": "best-loop@localhost",
}


def untracked() -> list[str]:
    out = git_paths("ls-files", "--others", "--exclude-standard", "--directory")
    return [p for p in out if p and not p.startswith(".loop/")]


def dirty_paths(base: str) -> list[str]:
    """base から変わっている追跡ファイル（承認後のコミットと未コミットの両方。消したものも含む）。"""
    return [p for p in git_paths("diff", "--name-only", base) if not p.startswith(".loop/")]


def _git_env(*args: str, env: dict[str, str], stdin: str | None = None) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        input=stdin,
        env=dict(os.environ, **env),
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def _entry(rel: str) -> tuple[str, str] | None:
    """作業ツリーの今の中身を (mode, オブジェクト) にする。なければ None（消えている）。"""
    path = ROOT / rel
    if path.is_symlink():
        blob = _git_env("hash-object", "-w", "--stdin", env={}, stdin=os.readlink(path)).strip()
        return "120000", blob
    if path.is_dir() and (path / ".git").exists():  # サブモジュール
        proc = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        return ("160000", proc.stdout.strip()) if proc.returncode == 0 else None
    if not path.exists() or path.is_dir():  # 消えた、またはファイルがディレクトリに変わった
        return None
    blob = git("hash-object", "-w", "--", rel).strip()
    return ("100755" if os.access(path, os.X_OK) else "100644"), blob


def take_snapshot(feature: str, base: str) -> dict[str, Any]:
    """開始時点の状態を記録する（作業ツリーにも index にも触らない）。"""
    dirty = dirty_paths(base)
    start_commit = base
    if dirty:
        with tempfile.TemporaryDirectory() as tmp:
            env = {"GIT_INDEX_FILE": str(Path(tmp) / "index"), **_IDENTITY}
            _git_env("read-tree", base, env=env)
            for rel in dirty:
                ent = _entry(rel)
                if ent is None:
                    _git_env("update-index", "--force-remove", "--", rel, env=env)
                else:
                    _git_env(
                        "update-index", "--add", "--cacheinfo", f"{ent[0]},{ent[1]},{rel}", env=env
                    )
            tree = _git_env("write-tree", env=env).strip()
            start_commit = _git_env(
                "commit-tree", tree, "-p", base, "-m", f"best-loop: {feature} の開始時点", env=env
            ).strip()
        # gc で消えないように ref を立てる（push はしない）
        git("update-ref", f"refs/best-loop/start/{feature}", start_commit)
    snap = {
        "base": base,
        "head": git("rev-parse", "HEAD").strip(),
        "dirty": dirty,
        "start_commit": start_commit,
        "untracked_before": untracked(),
        "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    write_json(feature_dir(feature) / START_NAME, snap)
    return snap


def load_snapshot(feature: str, base: str) -> dict[str, Any]:
    """開始時点の記録。なければ（以前の版で始めた実行）base からの比較になる記録を返す。"""
    snap = read_json(feature_dir(feature) / START_NAME)
    if isinstance(snap, dict) and snap.get("base") == base and snap.get("start_commit"):
        return snap
    before_txt = feature_dir(feature) / "untracked-before.txt"
    before = before_txt.read_text(encoding="utf-8").splitlines() if before_txt.exists() else []
    return {
        "base": base,
        "head": base,
        "dirty": [],
        "start_commit": base,
        "untracked_before": before,
    }


def _is_before(path: str, before: list[str]) -> bool:
    return any(path == b or (b.endswith("/") and path.startswith(b)) for b in before)


def new_untracked(snap: dict[str, Any]) -> list[str]:
    """開始時点にはなかった未追跡ファイル（個々のファイルで）。"""
    before = [str(b) for b in snap.get("untracked_before", [])]
    out = git_paths("ls-files", "--others", "--exclude-standard")
    return [p for p in out if not p.startswith(".loop/") and not _is_before(p, before)]


def run_files(snap: dict[str, Any]) -> list[str]:
    """この実行で変わったファイル（レビューの範囲）。"""
    start = str(snap["start_commit"])
    tracked = [
        p
        for p in git_paths("diff", "--name-only", "--diff-filter=d", start)
        if not p.startswith(".loop/")
    ]
    return sorted({*tracked, *new_untracked(snap)})


def run_patch(snap: dict[str, Any]) -> str:
    """この実行の差分（開始時点のスナップショット → 今の作業ツリー）。"""
    patch = git(
        "-c",
        "core.quotepath=false",
        "diff",
        "--no-renames",
        str(snap["start_commit"]),
        "--",
        ".",
        ":(exclude).loop",
    )
    for f in new_untracked(snap):
        proc = subprocess.run(
            ["git", "diff", "--no-index", "--", "/dev/null", f],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        patch += proc.stdout
    return patch
