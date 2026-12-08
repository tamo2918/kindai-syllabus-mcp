"""実サイトとの突き合わせスモーク(手動実行用・pytest には含めない)。

公式サイトに問い合わせるので、明示的に KINDAI_SYLLABUS_LIVE_SMOKE=1 を付けたときだけ動く。
1回の実行で最大4リクエスト(フォーム GET 1、学部 postback 1、検索 POST 1、詳細 GET 1)。
送信間隔は1秒以上・逐次。02:00〜07:00 JST は送信しない。キャッシュは使わない(毎回新しい一時DB)。

    KINDAI_SYLLABUS_LIVE_SMOKE=1 python scripts/smoke_live.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile

from kindai_syllabus_mcp.cache import SyllabusCache
from kindai_syllabus_mcp.client import KindaiSyllabusClient
from kindai_syllabus_mcp.service import SyllabusService

MAX_REQUESTS = 4


async def main() -> int:
    client = KindaiSyllabusClient(min_interval=2.0)
    if client.in_maintenance_window():
        print("メンテナンス時間帯(02:00〜07:00 JST)なので実行しません")
        return 2
    svc = SyllabusService(client=client, cache=SyllabusCache(os.path.join(tempfile.mkdtemp(), "smoke.sqlite3")))
    checks: dict[str, bool] = {}
    try:
        # 1) 学部→学科の postback(フォーム GET + postback POST)
        deps = await svc.list_departments("11N")
        checks["departments_11N"] = "情報学科" in [d["label"] for d in deps["departments"]]
        opts = await svc.list_search_options()
        checks["twelve_groups"] = all(g["options"] for g in opts["filters"])
        checks["nez_code_0010"] = any(
            o["code"] == "0010" and o["label"] == "1年次" for g in opts["filters"] if g["argument"] == "year_level"
            for o in g["options"]
        )
        # 2) 学科+開講期+科目名で検索(POST 1回。状態は 1) のものを再利用)
        res = await svc.search_courses(
            faculty="11N", department="情報学科", course_name="プログラミング", term=["前期", "後期"]
        )
        checks["search_has_items"] = res["total"] > 0
        checks["search_all_11N"] = all(i["faculty"] == "情報学部" for i in res["items"])
        print("[search]", res["total"], [(i["syllabus_no"], i["course_name"]) for i in res["items"][:5]])
        # 3) 詳細(GET 1回)
        d = await svc.get_course("2611N00015")
        checks["detail_name"] = d.course_name == "プログラミング基礎１"
        checks["detail_29_fields"] = len(d.fields) == 29 and not d.unknown_fields
        checks["detail_15_sessions"] = bool(d.lesson_plan) and len(d.lesson_plan) == 15
        checks["detail_eval_items"] = bool(d.evaluation_items)
    finally:
        await svc.aclose()
    checks["request_budget"] = client.request_count <= MAX_REQUESTS
    print(json.dumps(checks, ensure_ascii=False, indent=1))
    print("requests:", client.request_count, client.request_log)
    failures = [k for k, v in checks.items() if not v]
    print("FAILURES:", failures)
    return 1 if failures else 0


if __name__ == "__main__":
    if os.environ.get("KINDAI_SYLLABUS_LIVE_SMOKE") != "1":
        print("公式サイトに問い合わせるスモークです。KINDAI_SYLLABUS_LIVE_SMOKE=1 を付けて実行してください", file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(asyncio.run(main()))
