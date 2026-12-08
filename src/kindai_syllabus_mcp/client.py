"""公式サイトとのHTTP通信(読み取り専用)。

礼儀のための決まり(コードで強制する):
- 同時実行は1(通信全体をロックで直列化)
- 送信間隔は MIN_INTERVAL_FLOOR(1秒)以上。これより短い指定は切り上げる
- 毎日 02:00〜07:00 JST は送信しない(MaintenanceWindowError)
- 送るのは検索フォームの取得・送信と詳細ページの取得のみ。ログインはしない
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import Any, Awaitable, Callable, Mapping

import httpx

from .constants import (
    DETAIL_URL_TEMPLATE,
    ERROR_PATH,
    JST,
    MAINTENANCE_END_HOUR,
    MAINTENANCE_START_HOUR,
    MIN_INTERVAL_FLOOR,
    SEARCH_URL,
    SYLLABUS_NO_RE,
    USER_AGENT,
)
from .errors import (
    CourseNotFoundError,
    FormStateRejectedError,
    InvalidSyllabusNoError,
    MaintenanceWindowError,
    UpstreamResponseError,
)
from .parser import detect_maintenance

DEFAULT_TIMEOUT = 30.0
DEFAULT_MIN_INTERVAL = 1.0


def in_maintenance_window(now: datetime) -> bool:
    jst = now.astimezone(JST)
    return MAINTENANCE_START_HOUR <= jst.hour < MAINTENANCE_END_HOUR


class KindaiSyllabusClient:
    """近畿大学シラバスの読み取りクライアント(非同期)。"""

    def __init__(
        self,
        timeout: float = DEFAULT_TIMEOUT,
        min_interval: float = DEFAULT_MIN_INTERVAL,
        user_agent: str = USER_AGENT,
        http: httpx.AsyncClient | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        now: Callable[[], datetime] = lambda: datetime.now(JST),
    ) -> None:
        self.min_interval = max(float(min_interval), MIN_INTERVAL_FLOOR)
        self._owned = http is None
        self._http = http or httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            headers={
                "User-Agent": user_agent,
                "Accept-Language": "ja,en;q=0.8",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
            follow_redirects=False,
        )
        self._clock = clock
        self._sleep = sleep
        self._now = now
        self._lock = asyncio.Lock()
        self._last_request: float | None = None
        self.request_count = 0
        self.request_log: list[tuple[str, str]] = []

    async def aclose(self) -> None:
        if self._owned:
            await self._http.aclose()

    def in_maintenance_window(self) -> bool:
        return in_maintenance_window(self._now())

    # ---- 通信基本 ----

    async def _send(self, method: str, url: str, data: Mapping[str, str] | None = None) -> httpx.Response:
        async with self._lock:  # 同時実行1: 送信から受信完了までを直列化
            if self.in_maintenance_window():
                raise MaintenanceWindowError(
                    "公式サイトのメンテナンス時間帯(毎日 02:00〜07:00 JST)のため問い合わせません。"
                )
            if self._last_request is not None:
                wait = self.min_interval - (self._clock() - self._last_request)
                if wait > 0:
                    await self._sleep(wait)
            try:
                if method == "GET":
                    resp = await self._http.get(url)
                else:
                    resp = await self._http.post(
                        url, data=dict(data or {}), headers={"Content-Type": "application/x-www-form-urlencoded"}
                    )
            except httpx.HTTPError as exc:
                raise UpstreamResponseError(f"{method} に失敗: {url}: {type(exc).__name__}") from exc
            finally:
                self._last_request = self._clock()
                self.request_count += 1
                self.request_log.append((method, url))
        if resp.status_code == 503 or (resp.status_code == 200 and detect_maintenance(resp.text)):
            raise MaintenanceWindowError("公式サイトがメンテナンス中の応答を返しました")
        if resp.status_code >= 400:
            raise UpstreamResponseError(f"HTTP {resp.status_code}: {url}")
        return resp

    @staticmethod
    def _is_error_redirect(resp: httpx.Response) -> bool:
        return resp.status_code in (301, 302, 303, 307, 308) and ERROR_PATH in resp.headers.get("location", "")

    # ---- 検索 ----

    async def fetch_search_form(self) -> str:
        resp = await self._send("GET", SEARCH_URL)
        if resp.status_code != 200:
            raise UpstreamResponseError(f"検索フォームの取得で想定外の応答: HTTP {resp.status_code}")
        return resp.text

    async def post_search_form(self, data: Mapping[str, str]) -> str:
        """検索フォームを送信する(検索・学部変更の postback 共通)。"""
        resp = await self._send("POST", SEARCH_URL, data)
        if self._is_error_redirect(resp):
            raise FormStateRejectedError("公式サイトがフォーム状態を受け付けませんでした(共通エラーへのリダイレクト)")
        if resp.status_code != 200:
            raise UpstreamResponseError(f"検索の送信で想定外の応答: HTTP {resp.status_code}")
        return resp.text

    # ---- 詳細 ----

    async def fetch_detail(self, syllabus_no: str) -> str:
        if not SYLLABUS_NO_RE.fullmatch(syllabus_no or ""):
            raise InvalidSyllabusNoError(f"シラバス番号の形式が不正です: {syllabus_no!r} (例: 2611N00215)")
        resp = await self._send("GET", DETAIL_URL_TEMPLATE.format(no=syllabus_no))
        if self._is_error_redirect(resp):
            raise CourseNotFoundError(
                f"シラバス番号 {syllabus_no} は公開されていません(公式は共通エラーへ誘導。存在しない番号・未公開年度など)"
            )
        if resp.status_code != 200:
            raise UpstreamResponseError(f"詳細ページで想定外の応答: HTTP {resp.status_code}")
        if f"syllabusno={syllabus_no}" not in resp.text and syllabus_no not in resp.text:
            raise UpstreamResponseError("詳細ページ応答に要求したシラバス番号が現れませんでした")
        return resp.text
