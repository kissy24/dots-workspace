# dots-workspace

開発の依頼と受け入れ条件をローカルに残し、実装者・レビュアーに渡せる Markdown にする小さな CLI です。Python 3.10 以上と、このリポジトリの `dots.py` だけで動きます。API キー・外部パッケージは不要です。

## 試す

クローンしたリポジトリの直下で実行してください。データの保存先は毎回 `-w` で明示します。

```sh
WS="$HOME/dots-workspace-demo"
python3 dots.py -w "$WS" init
python3 dots.py -w "$WS" add empty-list --title "空一覧に案内を表示" \
  --accept "0件なら案内を表示する" --accept "1件以上なら従来の一覧を表示する"
python3 dots.py -w "$WS" list
python3 dots.py -w "$WS" handoff empty-list
```

`init` は既存データを上書きせず、`add` は同じ ID があれば停止します。新しいタスクの状態は `ready`。引き継ぎは標準出力だけに表示され、自動送信されません。詳細は `python3 dots.py --help`。

データは指定ディレクトリの `.dots-workspace/` にバージョン付き JSON として保存します。**公開リポジトリに実際の業務情報・個人のメモをコミットしないでください。** ローカルの Git 管理外ディレクトリを推奨します。

## 開発

```sh
python3 -B -m unittest discover -s tests -v
```

次の候補：着手・レビュー・完了の状態遷移、検証結果を添えた引き継ぎ。まずは作成と読み取りの互換性を維持します。
