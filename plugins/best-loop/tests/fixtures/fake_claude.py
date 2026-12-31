#!/usr/bin/env python3
"""run.sh の通しテスト用の偽 claude。実装役・レビュー役・plugin list のふりをする。

FAKE_SCENARIO（環境変数）:
  with-check     レビュー役が check つきで指摘し、修理役は直さない（直したと言うだけ）
  without-check  レビュー役が check なしで指摘し、修理役は直さない
作り直しの依頼（「これは作り直し」を含む）を受けた実装役だけが、重複のない形で書く。
呼ばれた引数は FAKE_LOG に1行ずつ JSON で残す。
"""

import json
import os
import re
import sys
from pathlib import Path

args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps(args, ensure_ascii=False) + "\n")

if args[:2] == ["plugin", "list"]:
    print(os.environ.get("FAKE_PLUGINS", "[]"))
    sys.exit(0)

prompt = args[args.index("-p") + 1] if "-p" in args else ""
root = Path.cwd()
code = root / "demo.py"
scenario = os.environ.get("FAKE_SCENARIO", "with-check")

BAD = """def clean(a, b, c):
    a = a if a == a else 0.0
    b = b if b == b else 0.0
    c = c if c == c else 0.0
    return a, b, c
"""
GOOD = """def _finite(x):
    return x if x == x else 0.0


def clean(a, b, c):
    return _finite(a), _finite(b), _finite(c)
"""

if "--agent" in args:
    agent = args[args.index("--agent") + 1]
    perspective = agent.split("review-", 1)[1]
    m = re.search(r"round_dir: \S*round-(\d+)", prompt)
    n = int(m.group(1)) if m else 1
    findings = []
    text = code.read_text(encoding="utf-8") if code.exists() else ""
    if perspective == "maintainability" and text.count("if ") >= 3:
        f = {
            "severity": "major",
            "file": "demo.py",
            "line": 2,
            # 毎回少し違う言い方にする（タイトルの近さだけでは同じ指摘と分からない）
            "title": [
                "NaN の置き換えが3か所にコピペされている",
                "同一ガードの重複",
                "共通化されていない検証",
            ][(n - 1) % 3],
            "evidence": "demo.py の2〜4行目に同じ式が3回ある",
            "locations": [{"file": "demo.py", "line": 2, "end_line": 4}],
            "fix": "_finite(x) という関数にまとめ、3か所から呼ぶ",
        }
        if n > 1:
            f["repeats"] = f"R{n - 1}-maintainability-1"
        if scenario == "with-check":
            f["check"] = "test $(grep -c 'if .* == ' demo.py) -le 1"
        findings.append(f)
    print(
        json.dumps(
            {
                "structured_output": {
                    "perspective": perspective,
                    "summary": "テスト",
                    "findings": findings,
                }
            }
        )
    )
    sys.exit(0)

# 実装役
if "これは作り直し" in prompt:
    code.write_text(GOOD, encoding="utf-8")
elif "to-fix.md" in prompt:
    m = re.search(r"(\S*round-\d+)/to-fix\.md", prompt)
    rd = root / m.group(1)
    keys = [x["key"] for x in json.loads((rd / "to-fix.json").read_text(encoding="utf-8"))]
    (rd / "responses.json").write_text(
        json.dumps([{"finding": k, "action": "fixed", "reason": "直した（つもり）"} for k in keys]),
        encoding="utf-8",
    )
    sys.exit(0)
else:
    code.write_text(BAD, encoding="utf-8")
tasks = next(root.glob("specs/*/tasks.md"))
tasks.write_text(tasks.read_text(encoding="utf-8").replace("- [ ]", "- [x]"), encoding="utf-8")
