"""承認時点（base）から今の作業ツリーまでに変わった行を求める。"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def git(repo: Path, *args: str) -> str:
    """repo で git を実行して標準出力を返す（失敗したら例外）。"""
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout


def changed_lines(repo: Path, base: str) -> dict[str, set[int]]:
    """ファイルごとの、base から追加・変更された行番号（今のファイルでの番号）。

    未追跡のファイルは全行が変わったものとして数える。
    """
    out: dict[str, set[int]] = {}
    diff = git(repo, "diff", "--unified=0", "--no-color", "--diff-filter=AMR", base)
    current: str | None = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[4:]
            current = path[2:] if path.startswith("b/") else None
            if current is not None:
                out.setdefault(current, set())
            continue
        m = _HUNK.match(line)
        if m and current is not None:
            start = int(m.group(1))
            count = int(m.group(2)) if m.group(2) is not None else 1
            out[current].update(range(start, start + count))
    for rel in git(repo, "ls-files", "--others", "--exclude-standard").splitlines():
        if not rel:
            continue
        try:
            n = len((repo / rel).read_text(encoding="utf-8").splitlines())
        except (OSError, UnicodeDecodeError):
            continue
        out[rel] = set(range(1, n + 1))
    return {k: v for k, v in out.items() if v}
