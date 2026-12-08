# 開発メモ

依存のインストール・テストは Docker コンテナの中で行う(ホストに venv を作らない)。

```sh
docker build -f docker/Dockerfile.dev -t kindai-syllabus-mcp-dev .
# オフラインテスト(ネットワーク自体を切って実行。テスト側でも未登録の通信とソケット接続を禁止している)
docker run --rm --network none kindai-syllabus-mcp-dev /opt/venv/bin/pytest
# stdio 疎通(通信なし)
docker run --rm --network none kindai-syllabus-mcp-dev /opt/venv/bin/python scripts/smoke_mcp_stdio.py
# 編集中のソースで回す場合
docker run --rm --network none --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD:/app" -w /app \
  kindai-syllabus-mcp-dev /opt/venv/bin/pytest
# 依存を変えたとき(ネットワークが要る)
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e UV_CACHE_DIR=/tmp/uv -v "$PWD:/app" -w /app \
  kindai-syllabus-mcp-dev uv lock
```

実サイトのスモーク(`scripts/smoke_live.py`)は `KINDAI_SYLLABUS_LIVE_SMOKE=1` を付けたときだけ動き、
1回で最大4リクエスト。02:00〜07:00 JST は動かない。むやみに繰り返さない。

## テストの約束

- `tests/` は実サイトと通信しない。`conftest.py` が全テストに respx のモック(未登録の要求は失敗)と
  ソケット接続の禁止を自動で掛ける。個々のテストに `@respx.mock` を付ける必要はない(付け忘れが事故にならない)。
- fixture は実物の小さなスナップショット(`tests/fixtures/README.md`)。作り直すときは調査で保存したページから
  `scripts/make_fixtures.py` で作る(メールアドレスは伏せる)。
- HTML 構造が変わったら、まず `docs/RESEARCH.md` を更新し、fixture を取り直してからパーサを直す。
