"""SQLiteキャッシュ(公開データのローカル再利用で公式サイトへの問い合わせを減らす)。

- 詳細: シラバス番号ごと(courses_v2)
- 検索結果: 条件のハッシュごと(searches_v2。公式件数込み)
- フォーム状態: 検索フォーム/学部 postback の HTML(form_states)。Cookie 無しで再利用できることを実測済み
期限切れの行も消さずに残し、メンテナンス時間帯には stale として返せるようにする。
旧版のテーブル(courses / search_runs)は読まない(形式が違うため)。
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
import time
from pathlib import Path
from typing import Optional

from .models import CourseDetail, SearchPage

DEFAULT_DB_PATH = Path.home() / ".cache" / "kindai-syllabus-mcp" / "cache.sqlite3"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS courses_v2 (
    syllabus_no   TEXT PRIMARY KEY,
    academic_year INTEGER NOT NULL,
    course_name   TEXT NOT NULL DEFAULT '',
    data_json     TEXT NOT NULL,
    fetched_at    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS searches_v2 (
    params_key TEXT PRIMARY KEY,
    page_json  TEXT NOT NULL,
    total      INTEGER NOT NULL,
    fetched_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS form_states (
    state_key  TEXT PRIMARY KEY,
    html       TEXT NOT NULL,
    fetched_at REAL NOT NULL
);
"""


def _default_db_path() -> Path:
    env = os.environ.get("KINDAI_SYLLABUS_DB")
    return Path(env).expanduser() if env else DEFAULT_DB_PATH


class SyllabusCache:
    """sqlite3 の軽いラッパ。操作は短いので to_thread で実行し、ロックで直列化する。"""

    def __init__(self, db_path: Path | str | None = None, clock=time.time) -> None:
        self.db_path = Path(db_path) if db_path else _default_db_path()
        self._conn: Optional[sqlite3.Connection] = None
        self._lock = asyncio.Lock()
        self._clock = clock

    def _connection(self) -> sqlite3.Connection:
        if self._conn is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._conn.executescript(_SCHEMA)
            self._conn.commit()
        return self._conn

    async def close(self) -> None:
        async with self._lock:
            conn, self._conn = self._conn, None
        if conn is not None:
            await asyncio.to_thread(conn.close)

    async def _run(self, fn):
        async with self._lock:
            return await asyncio.to_thread(fn)

    def _fresh(self, fetched_at: float, ttl: float | None) -> bool:
        return ttl is None or self._clock() - fetched_at <= ttl

    # ---- 詳細 ----

    async def get_detail(
        self, syllabus_no: str, ttl_seconds: float | None, allow_stale: bool = False
    ) -> CourseDetail | None:
        def _read():
            return self._connection().execute(
                "SELECT data_json, fetched_at FROM courses_v2 WHERE syllabus_no = ?", (syllabus_no,)
            ).fetchone()

        row = await self._run(_read)
        if row is None:
            return None
        fresh = self._fresh(float(row["fetched_at"]), ttl_seconds)
        if not fresh and not allow_stale:
            return None
        detail = CourseDetail.model_validate_json(row["data_json"])
        detail.cached = True
        detail.stale = not fresh
        return detail

    async def put_detail(self, detail: CourseDetail) -> None:
        data = detail.model_copy(update={"cached": False, "stale": False}).model_dump_json()

        def _write():
            conn = self._connection()
            conn.execute(
                """INSERT INTO courses_v2 (syllabus_no, academic_year, course_name, data_json, fetched_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(syllabus_no) DO UPDATE SET academic_year=excluded.academic_year,
                   course_name=excluded.course_name, data_json=excluded.data_json, fetched_at=excluded.fetched_at""",
                (detail.syllabus_no, detail.academic_year, detail.course_name, data, self._clock()),
            )
            conn.commit()

        await self._run(_write)

    # ---- 検索 ----

    async def get_search(
        self, params_key: str, ttl_seconds: float | None, allow_stale: bool = False
    ) -> tuple[SearchPage, float, bool] | None:
        """(結果, 取得時刻epoch, 期限切れか) を返す。"""

        def _read():
            return self._connection().execute(
                "SELECT page_json, fetched_at FROM searches_v2 WHERE params_key = ?", (params_key,)
            ).fetchone()

        row = await self._run(_read)
        if row is None:
            return None
        fetched_at = float(row["fetched_at"])
        fresh = self._fresh(fetched_at, ttl_seconds)
        if not fresh and not allow_stale:
            return None
        return SearchPage.model_validate_json(row["page_json"]), fetched_at, not fresh

    async def put_search(self, params_key: str, page: SearchPage) -> None:
        payload = page.model_dump_json()

        def _write():
            conn = self._connection()
            conn.execute(
                """INSERT INTO searches_v2 (params_key, page_json, total, fetched_at) VALUES (?, ?, ?, ?)
                   ON CONFLICT(params_key) DO UPDATE SET page_json=excluded.page_json,
                   total=excluded.total, fetched_at=excluded.fetched_at""",
                (params_key, payload, page.total, self._clock()),
            )
            conn.commit()

        await self._run(_write)

    # ---- フォーム状態 ----

    async def get_form_state(self, state_key: str, ttl_seconds: float | None) -> str | None:
        def _read():
            return self._connection().execute(
                "SELECT html, fetched_at FROM form_states WHERE state_key = ?", (state_key,)
            ).fetchone()

        row = await self._run(_read)
        if row is None or not self._fresh(float(row["fetched_at"]), ttl_seconds):
            return None
        return row["html"]

    async def put_form_state(self, state_key: str, html: str) -> None:
        def _write():
            conn = self._connection()
            conn.execute(
                """INSERT INTO form_states (state_key, html, fetched_at) VALUES (?, ?, ?)
                   ON CONFLICT(state_key) DO UPDATE SET html=excluded.html, fetched_at=excluded.fetched_at""",
                (state_key, html, self._clock()),
            )
            conn.commit()

        await self._run(_write)

    async def delete_form_states(self) -> None:
        def _write():
            conn = self._connection()
            conn.execute("DELETE FROM form_states")
            conn.commit()

        await self._run(_write)

    async def stats(self) -> dict[str, int]:
        def _read():
            conn = self._connection()
            return {
                t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("courses_v2", "searches_v2", "form_states")
            }

        return await self._run(_read)


__all__ = ["SyllabusCache", "DEFAULT_DB_PATH"]
