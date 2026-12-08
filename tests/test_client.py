"""HTTP クライアントのテスト(礼儀の決まり: 間隔・同時実行1・メンテナンス時間)。"""

from __future__ import annotations

import asyncio
import socket
from datetime import datetime

import httpx
import pytest
from respx.models import AllMockedAssertionError

from kindai_syllabus_mcp.client import KindaiSyllabusClient, in_maintenance_window
from kindai_syllabus_mcp.constants import JST
from kindai_syllabus_mcp.errors import (
    CourseNotFoundError,
    FormStateRejectedError,
    InvalidSyllabusNoError,
    MaintenanceWindowError,
    UpstreamResponseError,
)

from .conftest import DETAIL_URL, ERROR_LOCATION, SEARCH_URL, FakeTime, NetworkBlocked, load_fixture


def _client(ft: FakeTime, min_interval: float = 1.0) -> KindaiSyllabusClient:
    return KindaiSyllabusClient(min_interval=min_interval, clock=ft.clock, sleep=ft.sleep, now=ft.now)


# ---------------------------------------------------------------- テストの安全装置

async def test_unmocked_request_never_reaches_network(router) -> None:
    async with httpx.AsyncClient() as http:
        with pytest.raises(AllMockedAssertionError):
            await http.get("https://syllabus.itp.kindai.ac.jp/customer/Form/sy01000.aspx")


def test_raw_socket_connect_is_blocked() -> None:
    with pytest.raises(NetworkBlocked):
        socket.create_connection(("syllabus.itp.kindai.ac.jp", 443))


# ---------------------------------------------------------------- 間隔・同時実行

async def test_interval_has_one_second_floor_even_if_zero_requested(router, fake_time) -> None:
    router.get(SEARCH_URL).respond(200, text=load_fixture("search_form.html"))
    c = _client(fake_time, min_interval=0.0)
    assert c.min_interval == 1.0
    for _ in range(3):
        await c.fetch_search_form()
    assert fake_time.sleeps == [1.0, 1.0]  # 2回目と3回目の前に1秒ずつ待つ
    assert c.request_count == 3
    await c.aclose()


async def test_concurrent_calls_are_serialized(router, fake_time) -> None:
    active = 0
    peak = 0

    async def handler(request):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        active -= 1
        return httpx.Response(200, text=load_fixture("search_form.html"))

    router.get(SEARCH_URL).mock(side_effect=handler)
    c = _client(fake_time)
    await asyncio.gather(*(c.fetch_search_form() for _ in range(4)))
    assert peak == 1
    assert len(fake_time.sleeps) == 3
    await c.aclose()


# ---------------------------------------------------------------- メンテナンス時間

@pytest.mark.parametrize(
    "hour,expected", [(1, False), (2, True), (4, True), (6, True), (7, False), (12, False)]
)
def test_maintenance_window_hours(hour: int, expected: bool) -> None:
    assert in_maintenance_window(datetime(2026, 12, 8, hour, 30, tzinfo=JST)) is expected


async def test_no_request_during_maintenance(router) -> None:
    route = router.get(SEARCH_URL).respond(200, text="x")
    ft = FakeTime(now=datetime(2026, 12, 8, 3, 0, tzinfo=JST))
    c = _client(ft)
    with pytest.raises(MaintenanceWindowError):
        await c.fetch_search_form()
    assert not route.called and c.request_count == 0
    await c.aclose()


async def test_maintenance_like_response_is_detected(router, fake_time) -> None:
    router.get(SEARCH_URL).respond(200, text="<html><body>システムメンテナンス中です</body></html>")
    c = _client(fake_time)
    with pytest.raises(MaintenanceWindowError):
        await c.fetch_search_form()
    await c.aclose()


async def test_503_is_maintenance(router, fake_time) -> None:
    router.get(SEARCH_URL).respond(503, text="")
    c = _client(fake_time)
    with pytest.raises(MaintenanceWindowError):
        await c.fetch_search_form()
    await c.aclose()


# ---------------------------------------------------------------- 応答の扱い

async def test_detail_redirect_to_error_is_not_found(router, fake_time) -> None:
    router.get(DETAIL_URL).respond(302, headers={"location": ERROR_LOCATION})
    c = _client(fake_time)
    with pytest.raises(CourseNotFoundError):
        await c.fetch_detail("2711N00015")
    await c.aclose()


async def test_detail_invalid_format_rejected_before_http(router, fake_time) -> None:
    route = router.get(DETAIL_URL)
    c = _client(fake_time)
    for bad in ("123!", "2611n00015", "", "2611N0001"):
        with pytest.raises(InvalidSyllabusNoError):
            await c.fetch_detail(bad)
    assert not route.called
    await c.aclose()


async def test_post_redirect_is_state_rejected(router, fake_time) -> None:
    router.post(SEARCH_URL).respond(302, headers={"location": ERROR_LOCATION})
    c = _client(fake_time)
    with pytest.raises(FormStateRejectedError):
        await c.post_search_form({"btnSearch": "検索"})
    await c.aclose()


async def test_server_error_and_transport_error(router, fake_time) -> None:
    router.get(SEARCH_URL).respond(500, text="boom")
    router.get(DETAIL_URL).mock(side_effect=httpx.ConnectTimeout("timeout"))
    c = _client(fake_time)
    with pytest.raises(UpstreamResponseError):
        await c.fetch_search_form()
    with pytest.raises(UpstreamResponseError):
        await c.fetch_detail("2611N00015")
    assert c.request_count == 2
    await c.aclose()


async def test_request_headers_are_honest_and_read_only(router, fake_time) -> None:
    route = router.get(SEARCH_URL).respond(200, text=load_fixture("search_form.html"))
    c = _client(fake_time)
    await c.fetch_search_form()
    ua = route.calls[0].request.headers["user-agent"]
    assert ua.startswith("kindai-syllabus-mcp/") and "read-only" in ua
    await c.aclose()
