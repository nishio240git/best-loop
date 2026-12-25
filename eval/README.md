# eval/quality — ループの出力を外から測る品質の物差し

best-loop が作ったコードの質を、**ループのゲートやレビュー役とは別の道具・別の数え方**で測ります。
ゲートと同じ物差しで測ると、ゲートを足しただけで必ず良くなったように見えるからです。

| 物差し | 中身 | 道具 |
| :- | :- | :- |
| complexity | 関数ごとの循環的複雑度、複雑さの偏り（erosion E10）、変えた関数のうち上限を超えたもの | lizard（Python と C++） |
| tests | テストごとのいちばん強い確認（strong / weak / trivial / none）、AAA の印、確認と実行の混在 | Python は ast、GoogleTest は文字列 |
| coverage | 承認時点から変えた行・分岐のカバレッジ（全体の数字は参考） | coverage.py |
| mutation | 変えた行だけに変異を入れ、テストが落ちるか。生き残った変異の一覧 | Python は ast、C++ は演算子の入れ替え |

## 使い方

評価するリポジトリの**外**で動かします（作業ツリーは変えず、カバレッジとミューテーションは一時的な写しの中で回します）。

```bash
pip install lizard coverage
cd eval
python -m quality.run --repo /path/to/repo --base <承認時点のコミット> \
  --src 'loopdemo/*.py' --tests 'tests/test_rate_limit.py' \
  --py-tests tests.test_rate_limit \
  --mutation-test-cmd 'python -m unittest tests.test_rate_limit' --out report.json
```

C++（CHAMP ベンチ）の例:

```bash
python -m quality.run --repo ~/unitree-playground --base <承認時点> \
  --src 'bench/champ_go2/candidate/*' \
  --mutation-build-cmd 'make -s -C bench/champ_go2 build' \
  --mutation-test-cmd 'make -s -C bench/champ_go2 check' --mutation-limit 15
```

## 読み方の注意

- 生き残った変異には「等価な変異」（壊しても振る舞いが変わらない）が混ざります。題材 001-rate-limiter では
  生き残り2件がどちらも等価でした（後で上書きされる初期値、`<=` と `<` が同じ結果になる境界）。一覧を人が見て判断します
- ミューテーションは時間がかかるので、変えた行に絞り、`--mutation-limit` で数を抑えます（均等に間引く）
- この物差しを best-loop のゲートに入れたら、評価には別の物差し（固定した欠陥入りコードの検出率など）を使います
