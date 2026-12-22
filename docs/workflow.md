# 提出から人によるレビューまで

以下はリポジトリ直下で試す Bash の例です。データは一時ディレクトリに置きます。A と B は架空のコミット ID で、実在する Git オブジェクトは不要です。

```bash
set -o pipefail
WS=$(mktemp -d)
dots() { python3 dots.py -w "$WS" "$@"; }
candidates() { dots queue --json | python3 examples/review_candidates.py; }
A=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
B=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb

dots init
dots add empty-list --title "空一覧の表示" --accept "0件なら案内を表示" --accept "1件なら一覧を表示"
dots transition empty-list in_progress
dots evidence empty-list --revision "$A" --criterion 1 --result pass --summary "0件を確認"
dots transition empty-list in_review --revision "$A"
dots checklist empty-list
candidates  # 条件2の記録がないので出力なし（成功）
```

レビュアーが A を差し戻し、実装者が B を提出します。A の記録は B の合格にはなりません。

```bash
dots review empty-list --expect-revision "$A" --decision request-changes --summary "1件のケースも確認してください"
dots transition empty-list in_review --revision "$B"
dots checklist empty-list  # B の両条件は unverified
dots evidence empty-list --revision "$B" --criterion 1 --result pass --summary "B で0件を確認"
dots evidence empty-list --revision "$B" --criterion 2 --result pass --summary "B で1件を確認"
candidates  # empty-list
```

候補になっても承認はされません。A を見ていた別のレビュアーが古い ID で判断を送ると、次のコマンドは意図どおり失敗し、判断は保存されません。

```bash
dots review empty-list --expect-revision "$A" --decision approve --summary "A を確認"
```

人が引き継ぎと B の変更・検証内容を確認し、承認してよいと判断した場合だけ記録します。

```bash
dots handoff empty-list --brief
dots review empty-list --expect-revision "$B" --decision approve --summary "B の差分と両条件を確認"
candidates  # 完了したので出力なし
```

スクリプトが読むのは標準入力のスナップショットだけです。提出 ID があり、その版の全条件に合格記録があるタスクの ID を1行ずつ表示します。検証を自動実行したり、記録の正しさを保証したりはしません。別ツールから使う場合も、候補なしと入力エラーを区別するため、生成側・読み取り側の両方の終了状態を確認してください（Bash のパイプラインでは上の `set -o pipefail`）。
