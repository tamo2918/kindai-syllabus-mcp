"""CLI のテスト(オフライン。サービスは差し替え)。"""

from __future__ import annotations

import json

from kindai_syllabus_mcp import cli

from .conftest import SEARCH_URL, load_fixture, mock_detail, mock_form


async def test_cli_search_maps_arguments(router, service) -> None:
    mock_form(router)
    post = router.post(SEARCH_URL).respond(200, text=load_fixture("search_results.html"))
    args = cli._build_parser().parse_args(
        ["search", "--faculty", "11N", "--course", "プログラミング", "--term", "前期", "--term", "後期", "--json"]
    )
    data = await cli.run(args, service)
    assert data["total"] == 8
    assert "cbKKK_009=on" in post.calls[0].request.content.decode()


async def test_cli_course_single_and_multi(router, service) -> None:
    mock_detail(router, "2611N00015")
    mock_detail(router, "2611M00650")
    one = await cli.run(cli._build_parser().parse_args(["course", "2611N00015"]), service)
    assert one["course_name"] == "プログラミング基礎１"
    many = await cli.run(cli._build_parser().parse_args(["course", "2611N00015", "2611M00650"]), service)
    assert [m["syllabus_no"] for m in many] == ["2611N00015", "2611M00650"]


def test_cli_text_output(capsys) -> None:
    cli._print_text("search", {
        "total": 1, "page": 1, "returned": 1, "cached": False, "source_url": SEARCH_URL,
        "items": [{"syllabus_no": "2611N00213", "course_name": "ＡＩプログラミング", "teachers": ["吉原　和明"],
                   "year_level": "1年次", "credits_text": "2単位", "term": "後期", "requirement": "選択科目"}],
    })
    out = capsys.readouterr().out
    assert "2611N00213" in out and "全1件" in out
    cli._print_text("options", {"a": 1})
    assert json.loads(capsys.readouterr().out) == {"a": 1}
