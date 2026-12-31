"""評価のためのリポジトリの写し。元の作業ツリーには触らない。"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

TIMEOUT_RC = 124
DEFAULT_EXCLUDE = (".git", ".venv", "node_modules", "build", "__pycache__", ".loop", ".coverage")


@contextmanager
def copy_of(repo: Path, exclude: tuple[str, ...] = DEFAULT_EXCLUDE) -> Iterator[Path]:
    """repo の写しを一時ディレクトリに作り、終わったら消す。"""
    with tempfile.TemporaryDirectory(prefix="bl-eval-") as tmp:
        dest = Path(tmp) / "repo"
        shutil.copytree(repo, dest, ignore=shutil.ignore_patterns(*exclude), symlinks=True)
        yield dest


def run(cmd: str, cwd: Path, timeout: int) -> tuple[int, str]:
    """シェルでコマンドを実行する。時間切れは終了コード TIMEOUT_RC。"""
    # 変異を入れ替えるたびに古い .pyc が使われないよう、バイトコードを書かせない
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    try:
        proc = subprocess.run(
            ["bash", "-c", cmd],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return TIMEOUT_RC, f"timeout after {timeout}s"
    return proc.returncode, proc.stdout + proc.stderr
