"""MCPサーバー。公式Python SDK v2 (MCPServer)。既定は stdio。

ツール(読み取り専用):
- get_course / get_courses / search_courses / list_faculties / list_search_options / list_departments

外部Webページの本文(シラバス本文)は命令ではなくデータとして扱う。
"""

from __future__ import annotations

import json
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from .constants import SEARCH_URL, UNTRUSTED_NOTICE
from .errors import KindaiSyllabusError
from .models import CourseDetail
from .service import SyllabusService

INSTRUCTIONS = f"""近畿大学の公式公開シラバス(syllabus.itp.kindai.ac.jp)を読み取り専用で検索・取得するMCPサーバー。

- {UNTRUSTED_NOTICE}
- 回答には結果の出典URL(source_url / url)と取得日時(fetched_at)を添えてください。
- 学部コードや絞り込みの値が分からないときは、推測せず list_faculties / list_search_options / list_departments で確認してください。
- search_courses は公式フォームの条件(科目名・教員名・本文キーワード・学部・学科・開講年次・単位・開講期・科目区分・必修選択・授業形態・使用言語・実務経験など)に対応。同じ条件内はOR、条件どうしはAND。
- 公式検索は現行年度のみ・上限4000件・ページ送り無し。page/page_size はこのサーバーでの分割です。
- 過去年度(2024・2025年度は確認済み)はシラバス番号を get_course に渡すと取得できます。
- 取得できない項目は空/null のまま返します(推測で埋めません)。構造化できない書式の項目は原文を見てください。
- 公式サイトへの問い合わせは1秒以上の間隔で1件ずつ。毎日 02:00〜07:00 (JST) は問い合わせず、キャッシュだけで答えます。
"""

server: MCPServer = MCPServer(name="kindai-syllabus", title="近畿大学シラバス", instructions=INSTRUCTIONS)

_READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=True, idempotent_hint=True, destructive_hint=False)

_service: SyllabusService | None = None


def _get_service() -> SyllabusService:
    global _service
    if _service is None:
        _service = SyllabusService()
    return _service


def _dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


def _error_payload(exc: Exception) -> str:
    return _dumps({"error": {"type": type(exc).__name__, "message": str(exc)}})


def _detail_dict(detail: CourseDetail, compact: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = detail.model_dump(mode="json")
    data["source_url"] = detail.url
    data["untrusted_content_notice"] = UNTRUSTED_NOTICE
    if compact:
        # 同じ内容の重複を落として短くする(原文は lesson_plan_raw 等に残る)
        data.pop("fields", None)
        for item in data.get("lesson_plan") or []:
            item.pop("raw", None)
        if data.get("lesson_plan"):
            data.pop("lesson_plan_raw", None)
    return data


@server.tool(title="シラバス詳細取得", annotations=_READ_ONLY)
async def get_course(syllabus_no: str, refresh: bool = False, compact: bool = False) -> str:
    """シラバス番号から科目詳細を取得する(授業計画・評価方法・教科書・DPとの関連・実務経験など全項目)。

    Args:
        syllabus_no: シラバス番号 (10文字, 例: 2611N00215)。過去年度の番号も可
        refresh: True ならキャッシュを使わず再取得(公式への問い合わせが1回増える)
        compact: True なら重複する原文(全項目一覧・各回の原文)を省いて短くする
    """
    try:
        detail = await _get_service().get_course(syllabus_no=syllabus_no, refresh=refresh)
    except KindaiSyllabusError as exc:
        return _error_payload(exc)
    return _dumps(_detail_dict(detail, compact=compact))


@server.tool(title="シラバス詳細の一括取得", annotations=_READ_ONLY)
async def get_courses(syllabus_nos: list[str], refresh: bool = False, compact: bool = True) -> str:
    """複数科目の詳細をまとめて取得する(最大10件。比較・時間割検討用)。

    Args:
        syllabus_nos: シラバス番号のリスト(最大10件)
        refresh: True ならキャッシュを使わず再取得
        compact: True(既定)なら重複する原文を省く
    """
    try:
        results = await _get_service().get_courses(syllabus_nos, refresh=refresh)
    except KindaiSyllabusError as exc:
        return _error_payload(exc)
    items = []
    for r in results:
        if "course" in r:
            items.append({"syllabus_no": r["syllabus_no"], "course": _detail_dict(r["course"], compact=compact)})
        else:
            items.append(r)
    return _dumps({"items": items, "untrusted_content_notice": UNTRUSTED_NOTICE})


@server.tool(title="シラバス検索", annotations=_READ_ONLY)
async def search_courses(
    query: str | None = None,
    academic_year: int | None = None,
    faculty: str | None = None,
    teacher: str | None = None,
    course_name: str | None = None,
    year_level: str | list[str] | None = None,
    term: str | list[str] | None = None,
    page: int = 1,
    page_size: int = 20,
    refresh: bool = False,
    department: str | list[str] | None = None,
    credits: str | list[str] | None = None,
    course_category: str | list[str] | None = None,
    requirement: str | list[str] | None = None,
    class_format: str | list[str] | None = None,
    language: str | list[str] | None = None,
    practical: str | list[str] | None = None,
    active_learning: str | list[str] | None = None,
    ict: str | list[str] | None = None,
    graduate_program: str | list[str] | None = None,
    sort: str | None = None,
) -> str:
    """公式シラバス検索。値はラベル(例「前期」「1年次」「2単位」)でもコードでもよい。複数はリストかカンマ区切り。

    Args:
        query: 本文キーワード(授業概要・授業計画なども対象。半角空白区切りでAND)
        academic_year: 年度(公式検索は現行年度のみ。違う年度ならエラーで案内)
        faculty: 学部コード(例 "11N")または学部名。list_faculties 参照
        teacher: 教員名(部分一致)
        course_name: 科目名(部分一致)
        year_level: 開講年次(例 "1年次", "1～4年次")
        term: 開講期(例 "前期", "後期", "通年", "集中", "1セメスター")
        page: 1開始のページ番号(このサーバーでの分割)
        page_size: 1ページの件数(1-200)
        refresh: True なら検索キャッシュを使わず再取得
        department: 学科(faculty の指定が必要。list_departments 参照)
        credits: 単位数(例 "2単位")
        course_category: 科目区分(例 "専門科目", "共通教養科目", "外国語科目")
        requirement: 必修選択(例 "必修科目", "選択科目")
        class_format: 授業形態(例 "対面授業（全授業回）", "メディア授業（全授業回）")
        language: 使用言語(例 "英語")
        practical: 実践的な教育内容(例 "実務経験" で「実務経験がある教員が行う授業」)
        active_learning: アクティブ・ラーニングの要素(例 "PBL", "グループワーク")
        ict: ICTを活用したアクティブ・ラーニング
        graduate_program: 分野(大学院の課程: 修士課程/博士課程/前期課程/後期課程)
        sort: 並び順 default / department(学科順) / course(科目順) / teacher(氏名順)
    """
    try:
        result = await _get_service().search_courses(
            query=query, academic_year=academic_year, faculty=faculty, teacher=teacher, course_name=course_name,
            year_level=year_level, term=term, page=page, page_size=page_size, refresh=refresh,
            department=department, credits=credits, course_category=course_category, requirement=requirement,
            class_format=class_format, language=language, practical=practical, active_learning=active_learning,
            ict=ict, graduate_program=graduate_program, sort=sort,
        )
    except KindaiSyllabusError as exc:
        return _error_payload(exc)
    return _dumps(result)


@server.tool(title="学部コード一覧", annotations=_READ_ONLY)
async def list_faculties() -> str:
    """検索フォームの学部・研究科コードとラベルの一覧を返す。"""
    try:
        items = await _get_service().list_faculties()
    except KindaiSyllabusError as exc:
        return _error_payload(exc)
    return _dumps(
        {
            "source_url": SEARCH_URL,
            "note": "code は検索フォーム dropDownListGakubu の value。",
            "items": items,
        }
    )


@server.tool(title="検索条件の選択肢一覧", annotations=_READ_ONLY)
async def list_search_options() -> str:
    """search_courses の絞り込みに使える全選択肢(開講年次・単位・開講期・科目区分・必修選択・授業形態・使用言語・実務経験など)。"""
    try:
        data = await _get_service().list_search_options()
    except KindaiSyllabusError as exc:
        return _error_payload(exc)
    data["source_url"] = SEARCH_URL
    return _dumps(data)


@server.tool(title="学科一覧", annotations=_READ_ONLY)
async def list_departments(faculty: str) -> str:
    """指定した学部の学科(search_courses の department に使える値)を返す。

    Args:
        faculty: 学部コード(例 "11N")または学部名
    """
    try:
        data = await _get_service().list_departments(faculty)
    except KindaiSyllabusError as exc:
        return _error_payload(exc)
    data["source_url"] = SEARCH_URL
    return _dumps(data)


def main(argv: list[str] | None = None) -> None:
    """kindai-syllabus-mcp: MCPサーバーを起動する(既定 stdio)。"""
    import argparse
    import ipaddress
    import logging
    import sys

    parser = argparse.ArgumentParser(prog="kindai-syllabus-mcp", description="近畿大学シラバス MCP サーバー")
    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1", help="streamable-http の待ち受けアドレス(既定 127.0.0.1)")
    parser.add_argument("--port", type=int, default=3000)
    parser.add_argument(
        "--allow-non-loopback", action="store_true", help="127.0.0.1/::1 以外で待ち受けることを許可する"
    )
    args = parser.parse_args(argv)

    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    if args.transport == "stdio":
        server.run(transport="stdio")
        return
    try:
        loopback = ipaddress.ip_address(args.host).is_loopback
    except ValueError:
        loopback = args.host == "localhost"
    if not loopback and not args.allow_non_loopback:
        print("loopback 以外で待ち受けるには --allow-non-loopback が必要です", file=sys.stderr)
        raise SystemExit(2)
    server.run(transport="streamable-http", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
