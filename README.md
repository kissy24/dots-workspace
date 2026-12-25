# dots-workspace

開発の依頼と受け入れ条件をローカルに残し、実装者・レビュアーに渡せる Markdown にする小さな CLI です。Python 3.10 以上と、このリポジトリの `dots.py` だけで動きます。API キー・外部パッケージは不要です。

## まずはデモ

`python3 examples/demo.py` をリポジトリ直下で実行すると、2件の架空タスクを使い、着手・質問への回答・提出コミットごとの検証・手動レビューの記録を順に試せます。一時ワークスペースは終了時に削除されます。実際のワーカーや Git、AI サービスは起動しません。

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

依頼の背景や対象外の範囲も引き継ぐには、作成時に `add` に `--context "今回は表示のみ。保存形式は変えない"` を加えます。前後の空白を除いて1〜1000文字の表示可能な1行をそのまま記録し、`handoff` と `handoff --brief` に表示します。既存タスクの背景を後から書き換えるコマンドはありません。

全体の進捗は `python3 dots.py -w "$WS" status` で確認できます。状態別件数、未回答の質問、担当者、レビュー中の提出コミットと条件別件数を Markdown で表示します。読み取り専用で、実際のワーカーの稼働や承認を示すものではありません。同時更新中は、タスクごとの読み取り時点が異なる場合があります。

連携ツールは `status --json` で同じ記録を一度に取得できます。形式は `{"version":1,"state_counts":{"ready":0,"in_progress":0,"in_review":0,"done":0},"pending_decisions":[],"tasks":[]}`。
`pending_decisions` は完了タスクを含む全未回答質問（`decisions --json` と同じ項目）、`tasks` は未完了のみを ID 順に返します。各タスクは `list --json` の項目に `latest_progress` を加えます。この値は `null` または過去の自己申告 `{at,executor,summary}` で、現在の担当・稼働や承認を表しません。エラー時は標準出力が空で非ゼロ終了です。

長い履歴を省いて渡すには `handoff empty-list --brief`（`show` でも可）。全条件の最新結果と直近のレビュー判断・対象を表示します。詳しい履歴を見るには `--brief` を外してください。

1件をツールに渡すには `inspect empty-list --json`。どの状態でも、標準出力は次の形式のJSON 1件です。

```json
{"version":1,"task":{"id":"empty-list","title":"空一覧に案内を表示","state":"ready","submitted_revision":null,"counts":{"pass":0,"fail":0,"not-run":0,"unverified":2,"total":2},"assignees":{"executor":null,"reviewer":null},"criteria":[{"number":1,"text":"0件なら案内を表示する","result":"unverified"},{"number":2,"text":"1件以上なら従来の一覧を表示する","result":"unverified"}],"latest_review":null}}
```

`criteria` は登録順（1始まり）で、結果は `checklist` と同じ提出対象の最新記録から算出します。未設定の担当・提出対象・レビューは `null` です。
`latest_review` がある場合は `at`（UTC）、`decision`、`summary`、`revision`（未指定なら `null`）を返します。これは直近の判断で、現在の提出に対する判断とは限りません。
全履歴は含みません。エラー時は標準出力が空、理由は標準エラー、終了コードは非ゼロ。保存データは変更しません。

データは指定ディレクトリの `.dots-workspace/` にバージョン付き JSON として保存します。**公開リポジトリに実際の業務情報・個人のメモをコミットしないでください。** ローカルの Git 管理外ディレクトリを推奨します。

[提出から人によるレビューまでの実例](docs/workflow.md)

## 担当を記録する

```sh
python3 dots.py -w "$WS" assign empty-list --role executor --name team-a
python3 dots.py -w "$WS" list --role executor --assignee team-a --state ready
python3 dots.py -w "$WS" assign empty-list --role executor --clear
```

未完了のタスクに `executor`（実装）と `reviewer`（レビュー）の担当ラベルを各1件記録できます。再指定で置換します。
ラベルは前後の空白を除いて1〜80文字の表示可能な1行で、絞り込みは大文字・小文字を区別する完全一致です。
`handoff` と `--brief` に表示するローカルのメモで、権限・通知・起動・状態は変わりません。

担当ごとの作業を別のツールで拾うには `list --role executor --assignee team-a --state ready --json`。
`list --json` は状態を問わず、絞り込み後の一覧を `{"version":1,"tasks":[...]}` の形でID昇順に返します。
各要素は `inspect --json` と同じ `id`、`title`、`state`、`submitted_revision`、`counts`、`assignees` のみです。未設定の担当は `null`、該当なしなら `tasks` は空配列です。
読み取り専用で、失敗時は標準出力は空、理由は標準エラーに出し非ゼロで終了します。

### 同じタスクに二重着手しない

`list --state ready --json` で候補を見つけたら、着手前に次を実行します。

```sh
python3 dots.py -w "$WS" claim empty-list --executor team-a
```

`claim` は担当者の記録と `ready` → `in_progress` を一度に保存します。指定済みの担当者がいる場合は同じラベルだけが着手できます。
同じタスクを複数のワーカーが選んでも、成功したワーカーだけが作業を始めてください。失敗時は一覧を確認し直します。
これは協調するワーカー間の取り決めで、認証や継続的なロックではありません。

作業中の申し送りには `progress empty-list --executor team-a --summary "表示部分を実装、次は確認"` を使います。
着手中かつ担当ラベルが一致する場合だけ、1行1000文字以内の報告を最大100件まで追記できます。
`handoff` は全件、`handoff --brief` と `status` の未完了行は最新1件を、記録時の担当ラベル・UTC時刻とともに表示します。
返却・担当交代後も残る過去の自己申告で、現在の稼働、検証結果、レビュー承認を示すものではありません。

作業が中断したら、実装者が停止したことを確認してから `release empty-list --executor team-a` で返却します。
現在の実装者ラベルが一致したときだけ、担当解除と `in_progress` → `ready` を一度に保存します。
別の実装者は改めて `claim` できます。通常の `transition` ではこの逆戻りはできません。
返却はプロセスを停止せず、担当ラベルは認証ではありません。レビュー担当・検証記録・レビュー履歴は残ります。
次の提出では対象リビジョンを指定し、その内容を改めて検証してください。

## 状態を進める

`python3 dots.py -w "$WS" transition empty-list in_progress` で着手し、同じ形式で
`in_review`、`done` と進めます。差し戻しは `in_review` → `in_progress`。
状態の飛び越しと完了後の変更はできません。レビュー待ちは
`python3 dots.py -w "$WS" queue` でID順に確認できます。各行にはタイトル、合格条件数/全条件数、失敗・未実施・未確認の件数が表示されます。集計は確認用で、承認や状態変更は行いません。

他のツールからは `queue --json` を使えます。成功時の標準出力は次の形式の JSON 1件です。

```json
{"version":1,"tasks":[{"id":"empty-list","title":"空一覧に案内を表示","state":"in_review","submitted_revision":null,"counts":{"pass":1,"fail":0,"not-run":0,"unverified":1,"total":2}}]}
```

`tasks` は ID 昇順で、レビュー待ちがなければ空配列です。`submitted_revision` は提出時の Git ID（小文字）または `null`、件数は整数です。履歴は含みません。データが読めない場合は標準出力に何も出さず、標準エラーに理由を出して非ゼロで終了します。

レビュー対象を明示する場合は `transition empty-list in_review --revision COMMIT` を使います。COMMIT は40桁または64桁の完全な16進 Git ID です。Git は呼ばず、実在は確認しません。`handoff` で提出対象を確認でき、`review` の判断履歴にも残ります。差し戻しで今回の対象は解除され、再提出時には改めて指定します。

同じタスクの同時変更は再試行が必要なことがあります。異常終了後も busy が続く場合のみ、
対象の更新プロセスがないことを確認してから、保存先の空の `.transition-ID.lock` ディレクトリを外してください。

## 検証結果を引き継ぐ

`python3 dots.py -w "$WS" evidence empty-list --result pass --summary "空一覧の表示を確認"`
で手動の検証記録を追加します。結果は `pass` / `fail` / `not-run`。
`handoff` にUTC時刻と追加順で表示します。コマンド実行や結果の自動判定はしません。
受け入れ条件ごとに記録するには、たとえば上のコマンドに `--criterion 1` を追加します。番号は `handoff` の表示順（1始まり）です。
検証したコミットは `evidence` に `--revision COMMIT` を付けて記録します（提出前でも可）。
`checklist`・`handoff` の条件別結果と `queue` の件数には、提出リビジョンと一致する各条件の最新結果だけを使います。提出リビジョンがなければ、リビジョン未指定の記録だけを使います。該当記録がなければ `unverified`。条件番号なしの記録は集計せず、すべての記録を `handoff` の検証履歴に残します。
1件は1行1000文字以内、1タスク100件までです。状態は変更しません。

レビュー前に `python3 dots.py -w "$WS" checklist empty-list` を実行すると、各条件の最新結果と件数だけを確認できます。
記録なしは `unverified`、未実施と記録したものは `not-run` です。これは読み取り専用の一覧で、失敗や未確認があっても終了コードは0。承認の判定や状態変更はしません。

## レビューの判断を記録する

`python3 dots.py -w "$WS" review empty-list --decision approve --summary "修正とテストを確認"`
は、レビュー中のタスクに判断を記録して完了にします。`request-changes` なら着手中に戻します。
判断と状態は一緒に保存され、再提出後も履歴は残ります。`handoff` には検証結果とは別に表示します。

提出コミットを確認してから判断する場合は、`handoff` の `Submitted revision` を控え、その値を指定します。

```sh
python3 dots.py -w "$WS" handoff empty-list
# 表示された完全な ID をコピー（下記は例）
REVIEWED=0123456789abcdef0123456789abcdef01234567
python3 dots.py -w "$WS" review empty-list --expect-revision "$REVIEWED" --decision approve --summary "修正とテストを確認"
```

確認中に別コミットが再提出された場合や、提出コミットが未指定の場合は、承認も差し戻しも記録せず停止します。新しい引き継ぎを確認してください。`--expect-revision` を省略すると照合は行いません。

要約は1行1000文字以内、判断は1タスク100件まで。記録が不要なら従来の `transition` も利用できます。

## 人の判断が必要なとき

```sh
python3 dots.py -w "$WS" decision empty-list --ask "案内文は短い方を使いますか？"
python3 dots.py -w "$WS" decisions
python3 dots.py -w "$WS" decision empty-list --answer "短い方を使用" --number 1
```

`decisions` は未回答の質問をタスクID・質問番号順に表示します。番号はタスクごとの連番で、同時に開ける質問は1件です。
`decisions --json` は読み取り専用で、`{"version":1,"decisions":[{"task_id":"empty-list","number":1,"question":"案内文は短い方を使いますか？","asked_at":"2026-01-01T00:00:00Z"}]}` の形式です。未回答がなければ空配列、エラー時は標準出力が空で非ゼロ終了です。
`handoff --brief` は未回答の質問と直近に回答済みの質問・回答を表示します。全履歴は通常の `handoff` で確認できます。完了後の新規質問は不可ですが、既存の質問には回答できます。
質問・回答は各1行1000文字まで、1タスク100問までです。回答はローカルの記録であり、通知・実行の許可・レビュー承認・タスクの状態変更は行いません。

## 作業方法へのフィードバック

`feedback empty-list --from reviewer --observation "最後に確認が集中した" --suggestion "表示変更の直後に確認する"`
で着手中・レビュー中・完了後に改善案を記録できます。出所は自己申告のラベル（80文字以内）、観察・提案は各1行1000文字以内、1タスク100件までです。
通常の `handoff` は全件、`--brief` は最新1件を、記録時の状態・UTC時刻付きで表示します。検証や承認とは別の記録で、提案の自動適用・エージェント指示の変更・通知はしません。

`feedbacks` は返却・完了済みを含む全タスクの記録を、タスクID順・追記順で表示します。たとえば `feedbacks --from reviewer --json` で出所ラベルが完全一致する記録だけを取得できます。番号は絞り込み前のタスク内連番、状態は記録時点のものです。JSON は `{"version":1,"feedback":[...]}` で、各項目は `task_id, number, at, state, source, observation, suggestion`。該当なしは空配列です。読み取り専用で、提案は指示・承認ではありません。

採否を残す例：`feedback-outcome empty-list --number 1 --decision try --summary "次の表示変更で試す"`。
`try` は試す予定、`decline` は見送りです。完了・返却後も記録できますが、同じ番号には一度だけです。提案の実行・承認・効果の検証は行いません。
理由とUTC記録時刻は `feedbacks` のテキスト表示と `handoff`（短縮版は最新の提案のみ）で確認できます。
`feedbacks --unresolved` は未判断だけを元の番号で表示し、`--from`・`--json` と併用できます。JSON v1 の項目は従来どおりで採否や理由を含みません。

試した後は `feedback-result empty-list --number 1 --result helped --summary "修正直後に欠けたケースを発見できた"` のように結果を記録します。
`helped`（効果あり）、`not-helped`（効果なし）、`inconclusive`（判断できず）から選びます。記録できるのは `try` を選んだ提案に1回だけです。自己申告の記録であり、自動計測やコードの正しさの検証ではありません。
`feedbacks --awaiting-result` は試す予定のまま結果がない提案だけを表示します。`--from`・`--json` と併用できますが、`--unresolved` とは併用できません。結果と理由はテキスト表示・引き継ぎで確認でき、JSON v1 の形式は変わりません。

## ワークスペースの診断

`python3 dots.py -w "$WS" doctor` はマーカーと全タスクを読み取り専用で検査します。
不正なタスクはファイル名と理由をすべて標準エラーに表示し、非ゼロで終了します。
ロックや一時ファイルが見つかっただけなら警告して正常終了します。それだけでは書き込み中か中断後かは分かりません。ワーカーの停止を確認するまで、ロックを手動で削除しないでください。診断による修復・削除はありません。

## 開発

```sh
python3 -B -m unittest discover -s tests -v
```
