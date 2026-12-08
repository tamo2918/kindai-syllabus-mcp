# セットアップ / 運用メモ

## 実行方法

```sh
uv run --project /path/to/kindai-syllabus-mcp kindai-syllabus-mcp
```

stdio MCPサーバー。初回起動時にuvがvenvを整備してから起動する。

## MCPクライアントへの登録

### OpenCode (`~/.config/opencode/opencode.json`)

```json
{
  "mcp": {
    "kindai-syllabus": {
      "type": "local",
      "command": ["uv", "run", "--project", "/path/to/kindai-syllabus-mcp", "kindai-syllabus-mcp"],
      "enabled": true
    }
  }
}
```

セッションのツール一覧に `kindai-syllabus` (get_course / get_courses / search_courses / list_faculties / list_search_options / list_departments) が現れれば接続成功。

### Codex (`~/.codex/config.toml`)

```toml
[mcp_servers.kindai-syllabus]
command = "uv"
args = ["run", "--project", "/path/to/kindai-syllabus-mcp", "kindai-syllabus-mcp"]
```

### Hermes

Hermes を Docker コンテナで動かしている場合、ホストの uv パスはコンテナから見えないため stdio ではそのまま登録できない。
選択肢:

1. **HTTP で繋ぐ**: ホストで `uv run kindai-syllabus-mcp --transport streamable-http --host 127.0.0.1 --port 3000`
   を起動し、Hermes から `http://127.0.0.1:3000/mcp` に接続する(Hermes のコンテナがホストのネットワークを使える場合)。
   loopback 以外で待ち受けるには `--allow-non-loopback` が必要(認証は無いので公開しないこと)。
2. **コンテナ内で stdio 起動**: Hermes のコンテナにこのパッケージを入れて `kindai-syllabus-mcp` を stdio で起動する。

どちらにするかは Hermes 側の構成次第(このリポジトリではデプロイしない)。

## 環境変数

| 変数 | 既定 | 意味 |
|---|---|---|
| `KINDAI_SYLLABUS_DB` | `~/.cache/kindai-syllabus-mcp/cache.sqlite3` | SQLiteキャッシュの保存先 |
| `KINDAI_SYLLABUS_TIMEOUT` | `30.0` | HTTPタイムアウト秒 |
| `KINDAI_SYLLABUS_MIN_INTERVAL` | `1.0` | 送信の最小間隔秒(**1.0未満は1.0に切り上げ**) |
| `KINDAI_SYLLABUS_DETAIL_TTL_HOURS` | `720` (30日) | 詳細キャッシュの有効期限 |
| `KINDAI_SYLLABUS_SEARCH_TTL_HOURS` | `24` | 検索結果キャッシュの有効期限(旧版は6) |
| `KINDAI_SYLLABUS_FORM_TTL_HOURS` | `24` | 検索フォーム状態(ViewState)の再利用期限 |

旧版の `KINDAI_SYLLABUS_CUR_YEAR_SUFFIX` は廃止(年度は結果のシラバス番号で照合する)。

## テストとスモーク

開発時の実行方法(Docker 内・`--network none`)は `docs/DEVELOPMENT.md`。

```sh
uv run pytest                                              # オフライン(実サイト通信なし)
uv run python scripts/smoke_mcp_stdio.py                   # stdio 疎通(通信なし)
KINDAI_SYLLABUS_LIVE_SMOKE=1 uv run python scripts/smoke_live.py   # 実サイト突き合わせ(最大4リクエスト)
```

## トラブルシュート

- **HTML構造変化**: `SearchLayoutError` / `DetailLayoutError` が出たら公式ページの
  構造が変わった可能性。解析を`tests/fixtures`の実物スナップショットと比較して更新する。
- **検索がエラーJSONを返す**: `InvalidSearchConditionError` は値の誤り(エラー文に有効な値の一覧)。
  `SearchTooBroadError` は公式の4000件上限。`MaintenanceWindowError` は 02:00〜07:00 JST。
- **キャッシュが古い**: `refresh=True` で強制再取得。
- 旧プロセスが残っている場合(`ps aux | grep kindai-syllabus`)はkillすると
  MCPクライアントが次回要求時に再起動する。

## 更新運用

- ソース変更 → `uv run pytest` → スモーク → コミット。
- ソースは `/path/to/kindai-syllabus-mcp`(dev用, Git管理)。
- アプリマニフェスト `homelab.app.json` 経由で管理コンソールへ登録(常駐プロセスなし・stdio)。
