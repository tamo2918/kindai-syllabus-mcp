"""SQLite キャッシュのテスト(オフライン)。"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import pytest

from kindai_syllabus_mcp.cache import SyllabusCache
from kindai_syllabus_mcp.models import CourseDetail, CourseSummary, SearchPage


class Clock:
    def __init__(self) -> None:
        self.t = 1_000_000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture()
def clock() -> Clock:
    return Clock()


@pytest.fixture()
async def cache(tmp_path, clock):
    c = SyllabusCache(db_path=tmp_path / "cache.sqlite3", clock=clock)
    try:
        yield c
    finally:
        await c.close()


def _detail(no: str = "2611N00215", name: str = "科目A") -> CourseDetail:
    return CourseDetail(syllabus_no=no, academic_year=2026, course_name=name, fetched_at=datetime.now(timezone.utc))


async def test_detail_roundtrip_and_overwrite(cache: SyllabusCache) -> None:
    assert await cache.get_detail("2611N00215", ttl_seconds=None) is None
    await cache.put_detail(_detail(name="旧"))
    await cache.put_detail(_detail(name="新"))
    got = await cache.get_detail("2611N00215", ttl_seconds=None)
    assert got is not None and got.course_name == "新" and got.cached is True and got.stale is False


async def test_detail_ttl_and_stale(cache: SyllabusCache, clock: Clock) -> None:
    await cache.put_detail(_detail())
    clock.t += 100
    assert await cache.get_detail("2611N00215", ttl_seconds=50) is None
    stale = await cache.get_detail("2611N00215", ttl_seconds=50, allow_stale=True)
    assert stale is not None and stale.stale is True
    assert await cache.get_detail("2611N00215", ttl_seconds=500) is not None


async def test_cached_flags_are_not_persisted(cache: SyllabusCache) -> None:
    d = _detail()
    d.cached = True
    d.stale = True
    await cache.put_detail(d)
    got = await cache.get_detail("2611N00215", ttl_seconds=None)
    assert got.stale is False


async def test_search_roundtrip(cache: SyllabusCache, clock: Clock) -> None:
    page = SearchPage(total=1, items=[CourseSummary(syllabus_no="2611N00213", academic_year=2026)])
    await cache.put_search("k", page)
    got, fetched_at, stale = await cache.get_search("k", ttl_seconds=None)
    assert got.total == 1 and got.items[0].syllabus_no == "2611N00213" and fetched_at == clock.t and not stale
    clock.t += 10
    assert await cache.get_search("k", ttl_seconds=5) is None
    assert (await cache.get_search("k", ttl_seconds=5, allow_stale=True))[2] is True


async def test_form_state_roundtrip_and_delete(cache: SyllabusCache, clock: Clock) -> None:
    await cache.put_form_state("base", "<html>")
    assert await cache.get_form_state("base", ttl_seconds=60) == "<html>"
    clock.t += 120
    assert await cache.get_form_state("base", ttl_seconds=60) is None
    await cache.delete_form_states()
    assert (await cache.stats())["form_states"] == 0


async def test_old_v1_tables_are_left_untouched(tmp_path) -> None:
    db = tmp_path / "old.sqlite3"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE courses (syllabus_no TEXT PRIMARY KEY, data_json TEXT)")
        conn.execute("INSERT INTO courses VALUES ('2611N00215', '{}')")
    c = SyllabusCache(db_path=db)
    assert await c.get_detail("2611N00215", ttl_seconds=None) is None  # 旧形式は読まない
    await c.close()
