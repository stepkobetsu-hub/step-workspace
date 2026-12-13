# STEP Render ログイン・照会検証

Kfrontとコレクトのログイン・照会可否だけを確認する、オンデマンド実行用の検証コードです。

- 定期実行なし。既存の週次確認・アプリ設定は変更しません。
- 生徒マスタ更新、顧客登録、変更・削除、振替依頼、メール送信はありません。
- 認証は毎回新しいブラウザで1回だけ。エラーや追加認証で停止し、ログインを繰り返しません。
- 認証情報はRenderのEnvironmentに本人が設定します。実行引数やGitに渡しません。
- 結果は成功/失敗・段階・件数のみ。生徒氏名・口座・パスワード・Cookie・HTML・画面画像・トレースを保存しません。

## 配備設定

Render Workflow。root directoryはこのフォルダ。Pythonランタイム。

Build command: `pip install -r requirements.txt && PLAYWRIGHT_BROWSERS_PATH=0 python -m playwright install chromium`

Run command: `python main.py`

1. `browser_preflight` を入力 `[]` で実行し、`browser_ready` を確認。
2. Environmentに `.env.example` のキーを設定し、再デプロイ。
3. `login_lookup_probe` を `["kfront"]`、次に `["collect"]` で各1回実行。
4. `login_and_lookup_confirmed` が出た対象だけ成功として扱う。

COLLECT_PROBE_CODEには照会する既存顧客番号を指定します。パスワードの値はこの文書・チャットに書きません。

ブラウザ起動に必要なOS依存ライブラリがRenderのネイティブランタイムに不足していれば、認証の前に停止します。その場合はブラウザ起動可能なDocker構成へ切替が必要です（自動切替はしません）。

## 検証

`python -m unittest -v test_probe.py`

失敗結果には秘密を含む可能性がある生の例外を出力しません。`credentials_missing` は未設定であり、サイトから拒否されたことを意味しません。


## Render実機検証（2026-12-13 日本時間15:57〜15:58）

- 配備済みWorkflow: `wfl-dcf3r4fb9u1s738a4gf0`（My Workspace / Singapore）。手動配備・オンデマンド実行、定期実行なし。
- ブラウザ起動: `browser_ready` を確認。ブラウザは `PLAYWRIGHT_BROWSERS_PATH=0` でパッケージ内に配備。
- Kfront: 新規ブラウザから環境変数の認証で `login_and_lookup_confirmed`。2ページ・正常完了5件を確認。実行ID `trn-09h4gdcf43ommu3gg009dm7ug`。
- コレクト: 別の新規ブラウザから環境変数の認証で `login_and_lookup_confirmed`。設定された検証顧客番号の完全一致検索で1件。実行ID `trn-09h4gdcf441umu3gg009dm7v0`。
- 人による正規サイトの対話的ログインや既存Cookieは使用せず、Render実行環境だけで確認。今回の成功は今後のサイト変更・追加認証・パスワード変更時まで保証するものではありません。
- 生徒マスタ更新、コレクト顧客登録、メール送信、週次処理との接続は実行していません。既存週次タスク・管理画面の設定は維持。
- 認証情報はRender Environmentに本人が直接保存。ソース・実行引数・結果には含めません。


## 追加のRender実機検証（2026-12-13 日本時間16:17〜16:21）

- Kfrontを全期間・全2ページ（11件、正常完了5件）照会。指定コードの申込み3件に正常完了/完了なし。2件が登録処理中、1件は完了条件に当たらない別状態。個人名・銀行情報は記録していません。検証Version `wfv-dcf4ca8m7kps73d624bg`。
- コレクトはログイン後、顧客検索を実行せず「請求先顧客情報管理」→「個別登録」へ遷移し、画面A1130の顧客番号・氏名・氏名カナ・口座名義人の入力項目と登録ボタンの存在を確認。`registration_form_confirmed`、`submitClicked:false`。検証Version `wfv-dcf4e8ff3r2c73fmlld0`。
- ユーザーのChrome、対話的ログイン、Cookie引継ぎは使用せず、既存Render環境変数とRender側の新規ブラウザのみ使用。
- 初回の追加検証では検索後の画面操作がタイムアウトしたため、成功扱いにしていません。Kfrontは再照会で確認、コレクトは目的に不要な顧客検索を外すと個別登録画面を確認できました。
- 今回はRenderの配備時に、明示的な1回限りの検証を実施。完了後は起動コマンドを `python main.py` に戻し、確認処理を起動時に実行しない構成へ復帰します。定期実行・マスタ変更・顧客登録・メール送信なし。
- `focused_status_and_form_check` は学生コードを引数に指定するオンデマンド検証タスクです。通常の起動・定期処理では呼びません。
