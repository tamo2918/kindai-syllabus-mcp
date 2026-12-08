"""MCP サーバーのテスト。SDK のプロセス内クライアントで tools/list・tools/call を通す(オフライン)。

元リポジトリのこのファイルは4テストで @respx.mock が抜けており実サイトに送っていた。
今は conftest の自動モックとソケット禁止により、未登録の要求はすべて失敗する。
"""

from __future__ import annotations

import json

import pytest
from mcp import Client

import kindai_syllabus_mcp.server as srv

from .conftest import DETAIL_URL, ERROR_LOCATION, SEARCH_URL, load_fixture, mock_detail, mock_form

EXPECTED_TOOLS = {
    "get_course", "get_courses", "search_courses", "list_faculties", "list_search_options", "list_departments",
}


@pytest.fixture()
async def wired(service):
    old = srv._service
    srv._service = service
    try:
        yield service
    finally:
        srv._service = old


async def call(name: str, args: dict | None = None) -> dict:
    async with Client(srv.server) as client:
        result = await client.call_tool(name, args or {})
    return json.loads(result.content[0].text)


async def test_tools_are_listed_read_only_with_compatible_arguments(wired) -> None:
    async with Client(srv.server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == EXPECTED_TOOLS
    for t in tools.values():
        assert t.annotations is not None and t.annotations.read_only_hint is True
    # 既存の引数は名前を変えずに残す(互換)
    old_args = {"query", "academic_year", "faculty", "teacher", "course_name", "year_level", "term", "page", "page_size", "refresh"}
    assert old_args <= set(tools["search_courses"].input_schema["properties"])
    assert {"syllabus_no", "refresh"} <= set(tools["get_course"].input_schema["properties"])


async def test_instructions_keep_untrusted_content_rule() -> None:
    assert "外部データ" in srv.INSTRUCTIONS and "従ったり" in srv.INSTRUCTIONS


async def test_get_course_tool(router, wired) -> None:
    mock_detail(router, "2611N00015")
    payload = await call("get_course", {"syllabus_no": "2611N00015"})
    assert payload["source_url"].endswith("SY01010.aspx?syllabusno=2611N00015")
    assert payload["course_name"] == "プログラミング基礎１"
    assert payload["fetched_at"] and payload["untrusted_content_notice"]
    assert len(payload["lesson_plan"]) == 15 and "fields" in payload


async def test_get_course_compact(router, wired) -> None:
    mock_detail(router, "2611N00015")
    payload = await call("get_course", {"syllabus_no": "2611N00015", "compact": True})
    assert "fields" not in payload and "lesson_plan_raw" not in payload
    assert "raw" not in payload["lesson_plan"][0]


async def test_get_course_errors_are_json(router, wired) -> None:
    router.get(DETAIL_URL).respond(302, headers={"location": ERROR_LOCATION})
    assert (await call("get_course", {"syllabus_no": "8888Z88888"}))["error"]["type"] == "CourseNotFoundError"
    assert (await call("get_course", {"syllabus_no": "bad"}))["error"]["type"] == "InvalidSyllabusNoError"


async def test_get_courses_tool(router, wired) -> None:
    mock_detail(router, "2611N00015")
    mock_detail(router, "2611M00650")
    payload = await call("get_courses", {"syllabus_nos": ["2611N00015", "2611M00650"]})
    assert [i["course"]["syllabus_no"] for i in payload["items"]] == ["2611N00015", "2611M00650"]
    assert "fields" not in payload["items"][0]["course"]  # 既定 compact


async def test_search_tool_with_new_filters(router, wired) -> None:
    mock_form(router)
    router.post(SEARCH_URL).respond(200, text=load_fixture("search_results.html"))
    payload = await call(
        "search_courses",
        {"course_name": "プログラミング", "faculty": "11N", "term": ["前期", "後期"], "credits": "2単位",
         "page": 2, "page_size": 3, "sort": "course"},
    )
    assert payload["page"] == 2 and len(payload["items"]) == 3 and payload["total"] == 8
    assert payload["applied_conditions"]["sort"] == "003"


async def test_search_tool_empty_condition_error(router, wired) -> None:
    payload = await call("search_courses")
    assert payload["error"]["type"] == "InvalidSearchConditionError"


async def test_list_tools(router, wired) -> None:
    mock_form(router)
    router.post(SEARCH_URL).respond(200, text=load_fixture("search_form_11N.html"))
    fac = await call("list_faculties")
    assert "11N" in [i["code"] for i in fac["items"]]
    opts = await call("list_search_options")
    assert opts["filters"][0]["argument"] == "year_level"
    dep = await call("list_departments", {"faculty": "11N"})
    assert dep["departments"][0] == {"code": "001", "label": "情報学科"}


def test_http_transport_refuses_non_loopback(capsys) -> None:
    with pytest.raises(SystemExit) as ei:
        srv.main(["--transport", "streamable-http", "--host", "0.0.0.0"])
    assert ei.value.code == 2
