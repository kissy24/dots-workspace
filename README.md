# yu-stack

Codex CLI の依頼に **`$yu-stack` を付けたときだけ**、調査・レビュー・修正の進め方を切り替えるスキルです。見つけた関数ではなく、利用者が実際に通る入口で結果を確かめます。

```text
$yu-stack CSV で金額 0 が空欄になる。未入力は空欄のまま、0 は「0」と出して。
```

この例なら、0 と未入力の行を含む CSV を修正前後で比較します。変換関数のテストしか通せなかった場合は、CSV 出力まで確認したとは報告しません。

## 使う

Git と Python 3.8 以降がある環境で、yu-stack のルートから**導入先の Git ルート**を指定します。追加パッケージは不要です。

```sh
python3 install.py /path/to/project
cd /path/to/project
codex
```

Codex 内で `$` を入力して `yu-stack` を選択し、依頼を続けます。`/skills` でも確認できます。表示されなければ Codex を再起動し、同名スキルや無効化設定を確認してください。

| 依頼例 | 見るところ |
| --- | --- |
| `$yu-stack 退会済みユーザーが一覧に残る理由を調べて` | 編集せず、一覧が実際に呼ぶ処理から原因を追う |
| `$yu-stack 今回の差分をレビューして` | 編集せず、問題の箇所・発生条件・影響を示す |
| `$yu-stack 検索に前方一致を追加して。指定なしは完全一致のまま` | 新しい使い方と従来の条件を両方試す |
| `$yu-stack 並び順を維持して集計処理を整理して` | 同じ入力で変更前後の結果と順序を照合する |
| `$yu-stack 一覧の表示を速くして` | 同じデータ・条件で変更前後を測る |

「重複を除く」など結果が複数考えられ、既存仕様でも決まらないときは、最初と最後のどちらを残すかなど、違いが出る例で確認します。既存の作業を守り、修正後は未追跡ファイルを含めて今回の差分を見直します。

### 導入範囲・更新・削除

- コピー先は導入先の `.agents/skills/yu-stack/` のみです。内容は [SKILL.md](skills/yu-stack/SKILL.md)、[agents/openai.yaml](skills/yu-stack/agents/openai.yaml)、LICENSE。Git で共有するかはチームで決めてください。
- `AGENTS.md`、`config.toml`、モデル、推論強度、承認設定は変更しません。スキルの利用時に Python は不要です。
- 同名の導入先は上書きしません。`.agents` やその下の `skills` がシンボリックリンクの場合も中止します。更新・削除時はローカル変更を確認し、`yu-stack/` だけをスキル探索範囲の外に退避します。更新する場合は再度インストールします。コピー失敗時に残ったディレクトリも同様です。

## pstack から何を選んだか

[poteto 氏の pstack](https://github.com/cursor/plugins/blob/main/pstack/README.md) を参考に、Codex CLI 用に独立して書き直しました。Cursor や pstack の導入は不要です。

- **採用:** 依頼から必要な手順だけを選ぶこと、[不具合を同じ入口で再確認](https://github.com/cursor/plugins/blob/main/pstack/skills/poteto-mode/playbooks/bug-fix.md)すること、[リファクタリング前に動作を記録](https://github.com/cursor/plugins/blob/main/pstack/skills/poteto-mode/playbooks/refactoring.md)すること。
- **既定では行わない:** 複数モデルの競争、常時並列レビュー、自動委譲、無人ループ、CI 監視、PR 作成・マージ。1 セッションで進め、新しい根拠や仮説なしに同じ失敗を繰り返しません。
- **Codex に任せる:** [公式のスキル仕様](https://learn.chatgpt.com/docs/build-skills)で暗黙起動を無効化します。[AGENTS.md](https://learn.chatgpt.com/docs/agent-configuration/agents-md) のプロジェクトルールを尊重し、[公式の推奨](https://learn.chatgpt.com/guides/best-practices)に沿って目的・制約・確認条件を絞ります。

これは進め方の指示で、利用量や権限の強制上限ではありません。1 セッションでも複数のモデル呼び出しが発生し得ます。通常の Codex より安くなるとは限りません。

## 確かめる

```sh
python3 -B -m unittest discover -s tests -v
python3 -B tests/discovery.py
```

1 行目は一時 Git リポジトリへの導入・保護と使用量集計のテストです。2 行目は Codex CLI が必要です。隔離した `HOME` と `CODEX_HOME` で `codex app-server --stdio` の `skills/list` を呼び、ルートと配下だけで検出されるかを確認します。いずれもモデルへの依頼は送りません。

検出の成功は起動や回答品質の証明ではありません。通常の Codex と比べる場合は、[評価手順](EVALUATION.md)とローカル集計用の [usage.py](usage.py) を使えます。
