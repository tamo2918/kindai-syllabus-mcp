"""MCP stdio 接続のスモーク(手動実行用・pytest には含めない)。

既定は**通信なし**: サーバーを子プロセスとして stdio で起動し、tools/list と、
公式サイトに問い合わせずに終わる tools/call(形式エラー・空条件)だけを確かめる。

    python scripts/smoke_mcp_stdio.py              # 通信なし(--network none でも可)
    KINDAI_SYLLABUS_LIVE_SMOKE=1 python scripts/smoke_mcp_stdio.py --live   # get_course を1回だけ実通信

起動コマンドは KINDAI_MCP_SMOKE_CMD(既定: このPythonで -m kindai_syllabus_mcp.server)。
"""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import sys
import tempfile

from mcp import Client, StdioServerParameters

EXPECTED = {"get_course", "get_courses", "search_courses", "list_faculties", "list_search_options", "list_departments"}


async def main(live: bool) -> int:
    cmd = shlex.split(os.environ.get("KINDAI_MCP_SMOKE_CMD", f"{sys.executable} -m kindai_syllabus_mcp.server"))
    db = os.environ.get("KINDAI_SYLLABUS_DB") or os.path.join(tempfile.mkdtemp(), "smoke.sqlite3")
    params = StdioServerParameters(command=cmd[0], args=cmd[1:], env={**os.environ, "KINDAI_SYLLABUS_DB": db})
    failures = 0
    async with Client(params) as client:
        names = {t.name for t in (await client.list_tools()).tools}
        print("[tools/list]", sorted(names))
        failures += not EXPECTED <= names

        payload = json.loads((await client.call_tool("get_course", {"syllabus_no": "AB"})).content[0].text)
        print("[get_course invalid]", payload)
        failures += payload.get("error", {}).get("type") != "InvalidSyllabusNoError"

        payload = json.loads((await client.call_tool("search_courses", {})).content[0].text)
        print("[search empty]", payload)
        failures += payload.get("error", {}).get("type") != "InvalidSearchConditionError"

        if live:
            payload = json.loads(
                (await client.call_tool("get_course", {"syllabus_no": "2611N00015", "compact": True})).content[0].text
            )
            print("[get_course live]", payload.get("course_name"), payload.get("source_url"), payload.get("error"))
            failures += payload.get("course_name") != "プログラミング基礎１"
    print("FAILURES:", failures)
    return 1 if failures else 0


if __name__ == "__main__":
    live = "--live" in sys.argv
    if live and os.environ.get("KINDAI_SYLLABUS_LIVE_SMOKE") != "1":
        print("実通信するには KINDAI_SYLLABUS_LIVE_SMOKE=1 を設定してください", file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(asyncio.run(main(live)))
