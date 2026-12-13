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
