"""検索・詳細取得の手順(キャッシュ優先)。MCPツールと CLI から使う。"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Sequence

from .cache import SyllabusCache
from .client import KindaiSyllabusClient
from .constants import DETAIL_URL_TEMPLATE, SEARCH_RESULT_LIMIT, SEARCH_URL, SYLLABUS_NO_RE, UNTRUSTED_NOTICE
from .errors import (
    FormStateRejectedError,
    InvalidSearchConditionError,
    InvalidSyllabusNoError,
    KindaiSyllabusError,
    MaintenanceWindowError,
)
from .models import CheckboxOption, CourseDetail, SearchFormOptions, SearchPage
from .parser import (
    CHECKBOX_GROUP_KEYS,
    form_state_fields,
    normalize_label,
    parse_detail,
    parse_search_form,
    parse_search_results,
)

DEFAULT_DETAIL_TTL_HOURS = 24 * 30
DEFAULT_SEARCH_TTL_HOURS = 24
DEFAULT_FORM_TTL_HOURS = 24
MAX_BATCH = 10
MAX_PAGE_SIZE = 200

# 引数名 -> (チェックボックス接頭辞, 日本語名)
FILTER_GROUPS: dict[str, tuple[str, str]] = {
    key: (prefix, name)
    for prefix, key, name in (
        ("cbNEZ_", "year_level", "開講年次"),
        ("cbTNI_", "credits", "単位"),
        ("cbKKK_", "term", "開講期"),
        ("cbBNY_", "graduate_program", "分野(大学院課程)"),
        ("cbKKB_", "course_category", "科目区分"),
        ("cbHSS_", "requirement", "必修選択"),
        ("cbFOM_", "class_format", "授業形態"),
        ("cbACT_", "active_learning", "アクティブ・ラーニングの要素"),
        ("cbICT_", "ict", "ICTを活用したアクティブ・ラーニング"),
        ("cbLAG_", "language", "使用言語"),
        ("cbEXP_", "practical", "実践的な教育内容(実務経験等)"),
    )
}
assert set(FILTER_GROUPS) == set(CHECKBOX_GROUP_KEYS.values())

SORTS = {"default": "001", "department": "002", "course": "003", "teacher": "004"}

MATCHING_RULES = (
    "同じ条件の中で複数の値を指定するとOR、条件どうしはAND(実測)。query は本文キーワード検索で、"
    "半角空白区切りはAND。科目名・教員名は部分一致。公式検索は現行年度のみで、4000件を超えると結果を返さない。"
)


def _env_float(key: str, default: float) -> float:
    try:
        return float(os.environ.get(key, "") or default)
    except ValueError:
        return default


def normalize_syllabus_no(value: Any) -> str:
    no = str(value or "").strip().upper()
    if not SYLLABUS_NO_RE.fullmatch(no):
        raise InvalidSyllabusNoError(
            f"シラバス番号の形式が不正です: {value!r} (例: 2611N00215。年度2桁+8文字の英数字)"
        )
    return no


def _as_list(value: str | Sequence[str] | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [v.strip() for v in re.split(r"[,、，]+", value) if v.strip()]
    return [str(v).strip() for v in value if str(v).strip()]


def _resolve_option(value: str, options: Sequence[CheckboxOption], what: str) -> CheckboxOption:
    """値(ラベル/フィールド名/コード)を選択肢へ。完全一致 → 一意の部分一致。曖昧・不明はエラー。"""
    v = value.strip()
    for opt in options:
        if v in (opt.field, opt.code):
            return opt
    nv = normalize_label(v)
    exact = [o for o in options if normalize_label(o.label) == nv]
    if len(exact) == 1:
        return exact[0]
    partial = [o for o in options if nv and nv in normalize_label(o.label)]
    if len(partial) == 1:
        return partial[0]
    cands = partial or options
    raise InvalidSearchConditionError(
        f"{what}に {value!r} という選択肢はありません"
        + ("(複数に一致)" if len(partial) > 1 else "")
        + "。有効な値: "
        + " / ".join(o.label for o in cands[:30])
    )


class SyllabusService:
    """MCPツールから使う高レベルAPI。"""

    def __init__(self, client: KindaiSyllabusClient | None = None, cache: SyllabusCache | None = None) -> None:
        self.client = client or KindaiSyllabusClient(
            timeout=_env_float("KINDAI_SYLLABUS_TIMEOUT", 30.0),
            min_interval=_env_float("KINDAI_SYLLABUS_MIN_INTERVAL", 1.0),
        )
        self.cache = cache or SyllabusCache()
        self.detail_ttl = _env_float("KINDAI_SYLLABUS_DETAIL_TTL_HOURS", DEFAULT_DETAIL_TTL_HOURS) * 3600
        self.search_ttl = _env_float("KINDAI_SYLLABUS_SEARCH_TTL_HOURS", DEFAULT_SEARCH_TTL_HOURS) * 3600
        self.form_ttl = _env_float("KINDAI_SYLLABUS_FORM_TTL_HOURS", DEFAULT_FORM_TTL_HOURS) * 3600
        self._states: dict[str, str] = {}

    async def aclose(self) -> None:
        await self.client.aclose()
        await self.cache.close()

    # ================================================================ 詳細

    async def get_course(self, syllabus_no: str, refresh: bool = False) -> CourseDetail:
        no = normalize_syllabus_no(syllabus_no)
        if not refresh:
            cached = await self.cache.get_detail(no, ttl_seconds=self.detail_ttl)
            if cached is not None:
                return cached
        try:
            html = await self.client.fetch_detail(no)
        except MaintenanceWindowError:
            stale = await self.cache.get_detail(no, ttl_seconds=self.detail_ttl, allow_stale=True)
            if stale is not None:
                return stale
            raise
        detail = parse_detail(html, syllabus_no=no, url=DETAIL_URL_TEMPLATE.format(no=no))
        await self.cache.put_detail(detail)
        return detail

    async def get_courses(self, syllabus_nos: Sequence[str], refresh: bool = False) -> list[dict[str, Any]]:
        """複数科目の詳細(最大 MAX_BATCH 件。1件ずつ順に取得し、失敗は項目ごとに返す)。"""
        nos = list(dict.fromkeys(str(n).strip().upper() for n in syllabus_nos if str(n).strip()))
        if not nos:
            raise InvalidSearchConditionError("syllabus_nos が空です")
        if len(nos) > MAX_BATCH:
            raise InvalidSearchConditionError(f"一度に取得できるのは {MAX_BATCH} 件までです(指定 {len(nos)} 件)")
        out: list[dict[str, Any]] = []
        for no in nos:
            try:
                out.append({"syllabus_no": no, "course": await self.get_course(no, refresh=refresh)})
            except KindaiSyllabusError as exc:
                out.append({"syllabus_no": no, "error": {"type": type(exc).__name__, "message": str(exc)}})
        return out

    # ================================================================ フォーム状態

    async def _form_html(self, faculty: str | None = None, refresh: bool = False) -> str:
        """検索フォームの状態HTML。faculty 指定時はその学部を選んだ postback 後の状態(学科の選択肢を含む)。"""
        key = f"faculty:{faculty}" if faculty else "base"
        if not refresh:
            if key in self._states:
                return self._states[key]
            cached = await self.cache.get_form_state(key, ttl_seconds=self.form_ttl)
            if cached is not None:
                self._states[key] = cached
                return cached
        if faculty:
            base = await self._form_html(None, refresh=refresh)
            data = self._payload(base, faculty=faculty)
            data["__EVENTTARGET"] = "dropDownListGakubu"
            data.pop("btnSearch", None)
            html = await self.client.post_search_form(data)
        else:
            html = await self.client.fetch_search_form()
        parse_search_form(html)  # 構造を検証してから保存する
        self._states[key] = html
        await self.cache.put_form_state(key, html)
        return html

    async def _invalidate_states(self) -> None:
        self._states.clear()
        await self.cache.delete_form_states()

    async def search_form_options(self, faculty: str | None = None) -> SearchFormOptions:
        return parse_search_form(await self._form_html(faculty))

    @staticmethod
    def _payload(state_html: str, **kw: Any) -> dict[str, str]:
        data = form_state_fields(state_html)
        data.update(
            {
                "__EVENTTARGET": "",
                "__EVENTARGUMENT": "",
                "__LASTFOCUS": "",
                "dropDownListGakubu": kw.get("faculty") or "",
                "dropDownSort": kw.get("sort") or "001",
                "txtJoukenKamokuMei": kw.get("course_name") or "",
                "txtJoukenKyoinMei": kw.get("teacher") or "",
                "txtJoukenKeyword": kw.get("keyword") or "",
                "btnSearch": "検索",
            }
        )
        for field in kw.get("checkboxes") or ():
            data[field] = "on"
        return data

    # ================================================================ 一覧系

    async def list_faculties(self) -> list[dict[str, str]]:
        opts = await self.search_form_options()
        return [{"code": code, "label": label} for code, label in opts.faculties if code]

    async def list_search_options(self) -> dict[str, Any]:
        opts = await self.search_form_options()
        groups = []
        for key, (prefix, name) in FILTER_GROUPS.items():
            g = opts.groups.get(prefix)
            groups.append(
                {
                    "argument": key,
                    "heading": g.heading if g else name,
                    "options": [{"code": o.code, "label": o.label} for o in (g.options if g else [])],
                }
            )
        return {
            "faculties": [{"code": c, "label": lbl} for c, lbl in opts.faculties if c],
            "sorts": [{"argument": k, "code": v} for k, v in SORTS.items()],
            "filters": groups,
            "department": "学科は学部ごとに違うため list_departments(faculty) で取得",
            "matching_rules": MATCHING_RULES,
        }

    async def list_departments(self, faculty: str) -> dict[str, Any]:
        code = self._resolve_faculty(faculty, await self.search_form_options())
        if not code:
            raise InvalidSearchConditionError("faculty を指定してください(list_faculties の code またはラベル)")
        opts = await self.search_form_options(code)
        return {
            "faculty": code,
            "faculty_label": dict(opts.faculties).get(code, ""),
            "departments": [{"code": o.code, "label": o.label} for o in opts.departments],
        }

    # ================================================================ 検索

    def _resolve_faculty(self, faculty: str | None, opts: SearchFormOptions) -> str | None:
        if faculty in (None, ""):
            return None
        val = str(faculty).strip()
        labels = {c: lbl for c, lbl in opts.faculties if c}
        if val.upper() in labels:
            return val.upper()
        nv = normalize_label(val)
        exact = [c for c, lbl in labels.items() if normalize_label(lbl) == nv]
        if len(exact) == 1:
            return exact[0]
        partial = [c for c, lbl in labels.items() if nv and nv in normalize_label(lbl)]
        if len(partial) == 1:
            return partial[0]
        cands = [labels[c] for c in partial][:8]
        raise InvalidSearchConditionError(
            f"学部を特定できませんでした: {faculty!r}。list_faculties() の code を指定してください"
            + (f" (候補: {', '.join(cands)})" if cands else "")
        )

    async def search_courses(
        self,
        query: str | None = None,
        academic_year: int | None = None,
        faculty: str | None = None,
        teacher: str | None = None,
        course_name: str | None = None,
        year_level: str | Sequence[str] | None = None,
        term: str | Sequence[str] | None = None,
        page: int = 1,
        page_size: int = 20,
        refresh: bool = False,
        *,
        department: str | Sequence[str] | None = None,
        credits: str | Sequence[str] | None = None,
        graduate_program: str | Sequence[str] | None = None,
        course_category: str | Sequence[str] | None = None,
        requirement: str | Sequence[str] | None = None,
        class_format: str | Sequence[str] | None = None,
        active_learning: str | Sequence[str] | None = None,
        ict: str | Sequence[str] | None = None,
        language: str | Sequence[str] | None = None,
        practical: str | Sequence[str] | None = None,
        sort: str | None = None,
    ) -> dict[str, Any]:
        filters = {
            "year_level": year_level, "credits": credits, "term": term, "graduate_program": graduate_program,
            "course_category": course_category, "requirement": requirement, "class_format": class_format,
            "active_learning": active_learning, "ict": ict, "language": language, "practical": practical,
        }
        texts = {"query": query, "teacher": teacher, "course_name": course_name}
        texts = {k: (str(v).strip() if v is not None else "") for k, v in texts.items()}
        if not any(texts.values()) and not faculty and not any(_as_list(v) for v in filters.values()) and not department:
            raise InvalidSearchConditionError(
                "検索条件が空です(公式は条件なしだと4000件超で結果を返しません)。"
                "query / course_name / teacher / faculty / 開講期などを指定してください"
            )
        try:
            page = int(page)
            page_size = int(page_size)
        except (TypeError, ValueError) as exc:
            raise InvalidSearchConditionError("page と page_size は整数で指定してください") from exc
        if page < 1:
            raise InvalidSearchConditionError("page は1以上で指定してください")
        if not 1 <= page_size <= MAX_PAGE_SIZE:
            raise InvalidSearchConditionError(f"page_size は 1〜{MAX_PAGE_SIZE} で指定してください")
        for k, limit in (("query", 50), ("teacher", 50), ("course_name", 150)):
            if len(texts[k]) > limit:
                raise InvalidSearchConditionError(f"{k} は{limit}文字以内で指定してください(公式フォームの上限)")
        sort_code = None
        if sort not in (None, ""):
            sort_code = SORTS.get(str(sort)) or (str(sort) if str(sort) in SORTS.values() else None)
            if sort_code is None:
                raise InvalidSearchConditionError(f"sort は {list(SORTS)} のいずれかです")
        if academic_year is not None:
            # 公式検索に年度の選択は無く、現行年度のみ。年度はフォーム状態から確認できないため、
            # 結果のシラバス番号の年度と照合する(下で検証)。
            try:
                academic_year = int(academic_year)
            except (TypeError, ValueError) as exc:
                raise InvalidSearchConditionError("academic_year は西暦の整数で指定してください") from exc

        opts = await self.search_form_options()
        fac = self._resolve_faculty(faculty, opts)
        checkboxes: list[str] = []
        applied: dict[str, Any] = {}
        for key, raw in filters.items():
            values = _as_list(raw)
            if not values:
                continue
            prefix, name = FILTER_GROUPS[key]
            group = opts.groups.get(prefix)
            if group is None or not group.options:
                raise InvalidSearchConditionError(f"{name}の選択肢を検索フォームから読み取れませんでした")
            chosen = [_resolve_option(v, group.options, name) for v in values]
            checkboxes += [o.field for o in chosen]
            applied[key] = [o.label for o in chosen]
        state_faculty = None
        dept_values = _as_list(department)
        if dept_values:
            if not fac:
                raise InvalidSearchConditionError("department(学科)を使うときは faculty も指定してください")
            fopts = await self.search_form_options(fac)
            if not fopts.departments:
                raise InvalidSearchConditionError("この学部には学科の選択肢がありません")
            chosen = [_resolve_option(v, fopts.departments, "学科") for v in dept_values]
            checkboxes += [o.field for o in chosen]
            applied["department"] = [o.label for o in chosen]
            state_faculty = fac
        if fac:
            applied["faculty"] = f"{fac} {dict(opts.faculties).get(fac, '')}".strip()
        applied.update({k: v for k, v in texts.items() if v})
        if sort_code:
            applied["sort"] = sort_code

        key = hashlib.sha256(
            json.dumps(
                {"fac": fac, "cb": sorted(checkboxes), "sort": sort_code or "001", **texts},
                ensure_ascii=False,
                sort_keys=True,
            ).encode()
        ).hexdigest()[:32]

        result, fetched_at, cached, stale = None, None, False, False
        if not refresh:
            hit = await self.cache.get_search(key, ttl_seconds=self.search_ttl)
            if hit is not None:
                result, fetched_at, stale = hit
                cached = True
        if result is None:
            try:
                result = await self._run_search(
                    state_faculty, fac=fac, sort=sort_code, checkboxes=checkboxes,
                    course_name=texts["course_name"], teacher=texts["teacher"], keyword=texts["query"],
                )
                await self.cache.put_search(key, result)
                fetched_at = datetime.now(timezone.utc).timestamp()
            except MaintenanceWindowError:
                hit = await self.cache.get_search(key, ttl_seconds=self.search_ttl, allow_stale=True)
                if hit is None:
                    raise
                result, fetched_at, stale = hit
                cached = True

        items = result.items
        year_note = None
        if academic_year is not None:
            years = {i.academic_year for i in items}
            if years and years != {academic_year}:
                raise InvalidSearchConditionError(
                    f"公式検索は現行年度({', '.join(map(str, sorted(years)))})のみです。"
                    f"{academic_year}年度はシラバス番号が分かれば get_course で取得できます"
                    "(2024・2025年度の閲覧を確認済み)"
                )
            year_note = "academic_year は結果の年度と照合しただけで、公式検索に年度の指定はありません"

        start = (page - 1) * page_size
        page_items = items[start : start + page_size]
        resp: dict[str, Any] = {
            "items": [i.model_dump() for i in page_items],
            "total": result.total,
            "page": page,
            "page_size": page_size,
            "returned": len(page_items),
            "has_more": start + page_size < len(items),
            "applied_conditions": applied,
            "cached": cached,
            "stale": stale,
            "fetched_at": datetime.fromtimestamp(fetched_at or 0, timezone.utc).isoformat(),
            "source_url": SEARCH_URL,
            "note": "公式検索は全件を1応答で返す(ページ送り無し・上限"
            f"{SEARCH_RESULT_LIMIT}件)。page/page_size はこのサーバーでの分割です。" + MATCHING_RULES,
            "untrusted_content_notice": UNTRUSTED_NOTICE,
        }
        if year_note:
            resp["academic_year_note"] = year_note
        return resp

    async def _run_search(self, state_faculty: str | None, **kw: Any) -> SearchPage:
        """検索を1回送信する。保存済みの状態が拒否されたら、状態を取り直して1回だけ再送する。"""
        for attempt in range(2):
            state = await self._form_html(state_faculty, refresh=attempt > 0)
            try:
                html = await self.client.post_search_form(self._payload(state, faculty=kw["fac"], **kw))
            except FormStateRejectedError:
                if attempt == 0:
                    await self._invalidate_states()
                    continue
                raise
            return parse_search_results(html)
        raise AssertionError("unreachable")


__all__ = ["SyllabusService", "normalize_syllabus_no", "FILTER_GROUPS", "SORTS", "MAX_BATCH"]
