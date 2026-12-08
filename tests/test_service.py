"""サービス層(検索条件の解決・フォーム状態の再利用・キャッシュ・メンテナンス時)のテスト。"""

from __future__ import annotations

from datetime import datetime
from urllib.parse import parse_qs

import httpx
import pytest

from kindai_syllabus_mcp.constants import JST
from kindai_syllabus_mcp.errors import (
    CourseNotFoundError,
    FormStateRejectedError,
    InvalidSearchConditionError,
    InvalidSyllabusNoError,
    MaintenanceWindowError,
    SearchTooBroadError,
)
from kindai_syllabus_mcp.service import SyllabusService, normalize_syllabus_no

from .conftest import DETAIL_URL, ERROR_LOCATION, SEARCH_URL, FakeTime, load_fixture, mock_detail, mock_form


def body(call) -> dict[str, list[str]]:
    return parse_qs(call.request.content.decode(), keep_blank_values=True)


def on_fields(call) -> set[str]:
    return {k for k, v in body(call).items() if v == ["on"]}


# ================================================================ 詳細

async def test_get_course_caches_and_refresh(router, service: SyllabusService) -> None:
    route = mock_detail(router, "2611N00015")
    d = await service.get_course("2611N00015")
    assert d.course_name == "プログラミング基礎１" and d.cached is False
    again = await service.get_course("2611N00015")
    assert again.cached is True and route.call_count == 1
    await service.get_course("2611N00015", refresh=True)
    assert route.call_count == 2


async def test_get_course_normalizes_lowercase_and_spaces(router, service: SyllabusService) -> None:
    """公式は小文字の番号を共通エラーにする(実測)ので、送る前に大文字へ揃える。"""
    route = mock_detail(router, "2611N00015")
    d = await service.get_course(" 2611n00015 ")
    assert d.syllabus_no == "2611N00015" and route.called


async def test_get_course_invalid_never_sends(router, service: SyllabusService) -> None:
    route = router.get(DETAIL_URL)
    for bad in ("not-a-number", "", "2611N0001", None):
        with pytest.raises(InvalidSyllabusNoError):
            await service.get_course(bad)
    assert not route.called


async def test_get_course_past_year(router, service: SyllabusService) -> None:
    mock_detail(router, "2511N00015")
    d = await service.get_course("2511N00015")
    assert d.academic_year == 2025


async def test_get_course_not_found(router, service: SyllabusService) -> None:
    router.get(DETAIL_URL).respond(302, headers={"location": ERROR_LOCATION})
    with pytest.raises(CourseNotFoundError):
        await service.get_course("2611N99999")


async def test_get_courses_batch_with_partial_error(router, service: SyllabusService) -> None:
    mock_detail(router, "2611N00015")
    mock_detail(router, "2611M00650")
    router.get(DETAIL_URL, params={"syllabusno": "2611N99999"}).respond(302, headers={"location": ERROR_LOCATION})
    res = await service.get_courses(["2611N00015", "2611m00650", "2611N99999", "2611N00015"])
    assert [r["syllabus_no"] for r in res] == ["2611N00015", "2611M00650", "2611N99999"]
    assert res[2]["error"]["type"] == "CourseNotFoundError"
    assert res[0]["course"].course_name == "プログラミング基礎１"


async def test_get_courses_limit(router, service: SyllabusService) -> None:
    with pytest.raises(InvalidSearchConditionError):
        await service.get_courses([f"2611N000{i:02d}" for i in range(11)])
    with pytest.raises(InvalidSearchConditionError):
        await service.get_courses([])


def test_normalize_syllabus_no() -> None:
    assert normalize_syllabus_no("26z1100789") == "26Z1100789"


# ================================================================ メンテナンス時間

async def test_maintenance_serves_stale_cache_without_request(router, make_service) -> None:
    day = FakeTime()
    svc = make_service(time_source=day)
    route = mock_detail(router, "2611N00015")
    await svc.get_course("2611N00015")
    svc.detail_ttl = 0  # 期限切れ扱いにする
    day.now_value = datetime(2026, 12, 9, 3, 0, tzinfo=JST)
    d = await svc.get_course("2611N00015")
    assert d.stale is True and d.cached is True and route.call_count == 1


async def test_maintenance_without_cache_is_error(router, make_service) -> None:
    svc = make_service(time_source=FakeTime(now=datetime(2026, 12, 8, 2, 0, tzinfo=JST)))
    route = router.get(DETAIL_URL)
    with pytest.raises(MaintenanceWindowError):
        await svc.get_course("2611N00015")
    assert not route.called


# ================================================================ 検索

async def test_search_sends_form_state_and_texts(router, service: SyllabusService) -> None:
    mock_form(router)
    post = router.post(SEARCH_URL).respond(200, text=load_fixture("search_results.html"))
    res = await service.search_courses(course_name="プログラミング", faculty="情報学部", term=["前期", "後期"])
    b = body(post.calls[0])
    assert b["dropDownListGakubu"] == ["11N"]
    assert b["txtJoukenKamokuMei"] == ["プログラミング"]
    assert b["btnSearch"] == ["検索"]
    assert b["__VIEWSTATE"][0] and b["__EVENTVALIDATION"][0]
    assert "btnSearchReset" not in b
    assert on_fields(post.calls[0]) == {"cbKKK_009", "cbKKK_010"}
    assert res["total"] == 8 and res["returned"] == 8 and res["has_more"] is False
    assert res["applied_conditions"]["term"] == ["前期", "後期"]
    assert res["applied_conditions"]["faculty"] == "11N 情報学部"
    assert res["source_url"] == SEARCH_URL and "外部データ" in res["untrusted_content_notice"]


@pytest.mark.parametrize(
    "kwargs,expected",
    [
        ({"year_level": "1~4年次"}, {"cbNEZ_0090"}),  # 波ダッシュ・全角半角の揺れ
        ({"year_level": "0010"}, {"cbNEZ_0010"}),  # コード
        ({"credits": "0.5単位"}, {"cbTNI_0150"}),
        ({"credits": ["2単位", "cbTNI_0010"]}, {"cbTNI_0020", "cbTNI_0010"}),
        ({"course_category": "専門科目"}, {"cbKKB_004"}),
        ({"requirement": "必修科目"}, {"cbHSS_001"}),
        ({"class_format": "対面授業（全授業回）"}, {"cbFOM_010"}),
        ({"language": "英語"}, {"cbLAG_002"}),
        ({"practical": "実務経験"}, {"cbEXP_001"}),  # 一意な部分一致
        ({"active_learning": "PBL"}, {"cbACT_140"}),
        ({"ict": "双方向授業"}, {"cbICT_001"}),
        ({"graduate_program": "修士課程"}, {"cbBNY_001"}),
        ({"term": "前期、通年"}, {"cbKKK_009", "cbKKK_011"}),
    ],
)
async def test_search_filter_resolution(router, service: SyllabusService, kwargs, expected) -> None:
    mock_form(router)
    post = router.post(SEARCH_URL).respond(200, text=load_fixture("search_results.html"))
    await service.search_courses(faculty="11N", **kwargs)
    assert on_fields(post.calls[0]) == expected


async def test_search_unknown_or_ambiguous_values_are_errors(router, service: SyllabusService) -> None:
    mock_form(router)
    post = router.post(SEARCH_URL)
    with pytest.raises(InvalidSearchConditionError, match="有効な値"):
        await service.search_courses(course_name="X", year_level="小学1年生")
    with pytest.raises(InvalidSearchConditionError, match="複数に一致"):
        await service.search_courses(course_name="X", class_format="メディア授業")
    with pytest.raises(InvalidSearchConditionError):
        await service.search_courses(course_name="X", faculty="架空の学部")
    with pytest.raises(InvalidSearchConditionError):
        await service.search_courses(course_name="X", sort="random")
    assert not post.called


async def test_faculty_label_exact_beats_partial(router, service: SyllabusService) -> None:
    mock_form(router)
    opts = await service.search_form_options()
    assert service._resolve_faculty("理工学部", opts) == "115"
    assert service._resolve_faculty("産業理工学部", opts) == "11D"
    assert service._resolve_faculty("11n", opts) == "11N"


async def test_empty_condition_is_rejected_without_network(router, service: SyllabusService) -> None:
    get, post = mock_form(router), router.post(SEARCH_URL)
    with pytest.raises(InvalidSearchConditionError, match="4000"):
        await service.search_courses()
    with pytest.raises(InvalidSearchConditionError):
        await service.search_courses(query="  ", page_size=10)
    assert not get.called and not post.called


async def test_too_broad_and_no_hit(router, service: SyllabusService) -> None:
    mock_form(router)
    router.post(SEARCH_URL).mock(
        side_effect=[
            httpx.Response(200, text=load_fixture("search_too_many.html")),
            httpx.Response(200, text=load_fixture("search_no_hit.html")),
        ]
    )
    with pytest.raises(SearchTooBroadError):
        await service.search_courses(term="前期")
    res = await service.search_courses(faculty="251", year_level="1年次")
    assert res["total"] == 0 and res["items"] == []


async def test_local_pagination(router, service: SyllabusService) -> None:
    mock_form(router)
    router.post(SEARCH_URL).respond(200, text=load_fixture("search_results.html"))
    res = await service.search_courses(course_name="プログラミング", page=2, page_size=3)
    assert res["page"] == 2 and res["returned"] == 3 and res["has_more"] is True and res["total"] == 8
    last = await service.search_courses(course_name="プログラミング", page=3, page_size=3)
    assert last["returned"] == 2 and last["has_more"] is False and last["cached"] is True
    for bad in ({"page": 0}, {"page_size": 0}, {"page_size": 201}, {"page": "x"}):
        with pytest.raises(InvalidSearchConditionError):
            await service.search_courses(course_name="プログラミング", **bad)


async def test_search_cache_avoids_second_request(router, service: SyllabusService) -> None:
    get = mock_form(router)
    post = router.post(SEARCH_URL).respond(200, text=load_fixture("search_results.html"))
    await service.search_courses(course_name="プログラミング", term="前期")
    res = await service.search_courses(course_name="プログラミング", term=["前期"])
    assert res["cached"] is True and get.call_count == 1 and post.call_count == 1
    await service.search_courses(course_name="プログラミング", term="前期", refresh=True)
    assert post.call_count == 2


async def test_form_state_is_reused_across_processes(router, make_service) -> None:
    """フォーム状態は SQLite に残し、次のプロセスは GET せずに POST 1回で検索できる(Cookie 不要を実測済み)。"""
    get = mock_form(router)
    post = router.post(SEARCH_URL).respond(200, text=load_fixture("search_results.html"))
    first = make_service("shared.sqlite3")
    await first.search_courses(course_name="プログラミング")
    second = make_service("shared.sqlite3")
    await second.search_courses(teacher="吉原")
    assert get.call_count == 1 and post.call_count == 2


async def test_rejected_state_is_refetched_once(router, service: SyllabusService) -> None:
    get = mock_form(router)
    post = router.post(SEARCH_URL).mock(
        side_effect=[
            httpx.Response(302, headers={"location": ERROR_LOCATION}),
            httpx.Response(200, text=load_fixture("search_results.html")),
        ]
    )
    res = await service.search_courses(course_name="プログラミング")
    assert res["total"] == 8 and get.call_count == 2 and post.call_count == 2


async def test_rejected_twice_gives_up(router, service: SyllabusService) -> None:
    mock_form(router)
    post = router.post(SEARCH_URL).respond(302, headers={"location": ERROR_LOCATION})
    with pytest.raises(FormStateRejectedError):
        await service.search_courses(course_name="プログラミング")
    assert post.call_count == 2  # 無限に再送しない


async def test_department_uses_faculty_postback_state(router, service: SyllabusService) -> None:
    mock_form(router)
    post = router.post(SEARCH_URL).mock(
        side_effect=[
            httpx.Response(200, text=load_fixture("search_form_11N.html")),  # autopostback
            httpx.Response(200, text=load_fixture("search_results.html")),  # 検索
        ]
    )
    res = await service.search_courses(faculty="11N", department="情報学科", year_level="1年次")
    pb, search = body(post.calls[0]), body(post.calls[1])
    assert pb["__EVENTTARGET"] == ["dropDownListGakubu"] and "btnSearch" not in pb
    assert search["__EVENTTARGET"] == [""] and search["btnSearch"] == ["検索"]
    assert on_fields(post.calls[1]) == {"cbGKK_11N_001", "cbNEZ_0010"}
    # postback 後の状態で送っている(初期状態の EventValidation では 302 になることを実測)
    assert search["__EVENTVALIDATION"] != body(post.calls[0])["__EVENTVALIDATION"]
    assert res["applied_conditions"]["department"] == ["情報学科"]


async def test_department_requires_faculty(router, service: SyllabusService) -> None:
    mock_form(router)
    with pytest.raises(InvalidSearchConditionError):
        await service.search_courses(department="情報学科")


async def test_list_departments(router, service: SyllabusService) -> None:
    mock_form(router)
    router.post(SEARCH_URL).respond(200, text=load_fixture("search_form_11N.html"))
    res = await service.list_departments("情報学部")
    assert res["faculty"] == "11N" and [d["label"] for d in res["departments"]][0] == "情報学科"


async def test_list_search_options_and_faculties(router, service: SyllabusService) -> None:
    get = mock_form(router)
    opts = await service.list_search_options()
    args = [g["argument"] for g in opts["filters"]]
    assert args == [
        "year_level", "credits", "term", "graduate_program", "course_category", "requirement",
        "class_format", "active_learning", "ict", "language", "practical",
    ]
    assert all(g["options"] for g in opts["filters"])
    fac = await service.list_faculties()
    assert {"code": "11N", "label": "情報学部"} in fac
    assert get.call_count == 1


async def test_academic_year_other_than_current_is_explained(router, service: SyllabusService) -> None:
    mock_form(router)
    router.post(SEARCH_URL).respond(200, text=load_fixture("search_results.html"))
    with pytest.raises(InvalidSearchConditionError, match="get_course"):
        await service.search_courses(course_name="プログラミング", academic_year=2025)
    ok = await service.search_courses(course_name="プログラミング", academic_year=2026)
    assert ok["total"] == 8 and "academic_year_note" in ok


async def test_search_during_maintenance_uses_stale_cache(router, make_service) -> None:
    ft = FakeTime()
    svc = make_service(time_source=ft)
    mock_form(router)
    post = router.post(SEARCH_URL).respond(200, text=load_fixture("search_results.html"))
    await svc.search_courses(course_name="プログラミング")
    svc.search_ttl = 0
    ft.now_value = datetime(2026, 12, 9, 2, 30, tzinfo=JST)
    res = await svc.search_courses(course_name="プログラミング")
    assert res["stale"] is True and post.call_count == 1
    with pytest.raises(MaintenanceWindowError):
        await svc.search_courses(course_name="別の条件")


async def test_text_length_limits(router, service: SyllabusService) -> None:
    with pytest.raises(InvalidSearchConditionError):
        await service.search_courses(query="あ" * 51)
