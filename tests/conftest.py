"""テスト共通。全テストはオフライン(実サイトと通信しない)。

二重の防御:
1. 全テストに自動で respx のモックを掛け、登録していない HTTP 要求はすべて失敗させる
   (元実装の「@respx.mock の付け忘れで実サイトに送ってしまう」不具合を構造的に防ぐ)
2. ソケットの接続自体も禁止する(httpx 以外の経路で通信しようとしても失敗する)
さらに Docker では --network none で実行する(docs/DEVELOPMENT.md)。
"""

from __future__ import annotations

import socket
from datetime import datetime
from pathlib import Path

import pytest
import respx

from kindai_syllabus_mcp.cache import SyllabusCache
from kindai_syllabus_mcp.client import KindaiSyllabusClient
from kindai_syllabus_mcp.constants import JST
from kindai_syllabus_mcp.service import SyllabusService

FIXTURES_DIR = Path(__file__).parent / "fixtures"
SEARCH_URL = "https://syllabus.itp.kindai.ac.jp/customer/Form/sy01000.aspx"
DETAIL_URL = "https://syllabus.itp.kindai.ac.jp/customer/Form/SY01010.aspx"
ERROR_LOCATION = "/customer/include/error.html"


def load_fixture(name: str) -> str:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


class NetworkBlocked(RuntimeError):
    pass


@pytest.fixture(autouse=True)
def _block_sockets(monkeypatch):
    def deny(*_a, **_k):
        raise NetworkBlocked("テスト中のネットワーク接続は禁止されています")

    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(socket.socket, "connect_ex", deny)
    monkeypatch.setattr(socket, "create_connection", deny)
    yield


@pytest.fixture(autouse=True)
def router():
    """全テストに掛かる respx ルーター。未登録の要求は AllMockedAssertionError になる。"""
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as r:
        yield r


class FakeTime:
    """送信間隔のテスト用: 時計と sleep を差し替え、実際には待たない。"""

    def __init__(self, now: datetime | None = None) -> None:
        self.t = 1000.0
        self.sleeps: list[float] = []
        self.now_value = now or datetime(2026, 12, 8, 10, 0, tzinfo=JST)

    def clock(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds

    def now(self) -> datetime:
        return self.now_value


@pytest.fixture()
def fake_time() -> FakeTime:
    return FakeTime()


@pytest.fixture()
async def make_service(tmp_path, fake_time):
    created: list[SyllabusService] = []

    def _make(db_name: str = "cache.sqlite3", time_source: FakeTime | None = None) -> SyllabusService:
        ft = time_source or fake_time
        client = KindaiSyllabusClient(clock=ft.clock, sleep=ft.sleep, now=ft.now)
        svc = SyllabusService(client=client, cache=SyllabusCache(db_path=tmp_path / db_name))
        created.append(svc)
        return svc

    yield _make
    for svc in created:
        await svc.aclose()


@pytest.fixture()
async def service(make_service):
    return make_service()


def mock_form(router, html: str | None = None):
    return router.get(SEARCH_URL).respond(200, text=html or load_fixture("search_form.html"))


def mock_detail(router, no: str, fixture: str | None = None):
    return router.get(DETAIL_URL, params={"syllabusno": no}).respond(
        200, text=load_fixture(fixture or f"detail_{no}.html")
    )
