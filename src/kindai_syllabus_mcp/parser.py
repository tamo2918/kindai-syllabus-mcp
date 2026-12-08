"""HTML解析専用モジュール(通信しない)。

方針:
- 構造判断は id ではなく見出しテキストと列順に依拠する(id 名と内容が食い違う箇所がある)。
- 期待する構造が無い場合はレイアウトエラーで失敗させ、壊れたデータを返さない。
- 取得できない項目は推測せず空/None にする。原文は必ず残す。
- 公式の「0件」「4000件超」表示は構造変化と区別して扱う。
"""

from __future__ import annotations

import html as html_lib
import re
import unicodedata
from datetime import datetime, timezone
from typing import Sequence

from bs4 import BeautifulSoup, NavigableString, Tag

from .constants import (
    ACTIVE_LEARNING_LABELS,
    DETAIL_URL_TEMPLATE,
    PRACTICAL_LABELS,
    PRACTITIONER_LABEL,
    SEARCH_RESULT_LIMIT,
    SEARCH_URL,
)
from .errors import (
    CourseNotFoundError,
    DetailLayoutError,
    MaintenanceWindowError,
    SearchLayoutError,
    SearchTooBroadError,
    UpstreamResponseError,
)
from .models import (
    BookItem,
    BookList,
    CheckboxGroup,
    CheckboxOption,
    CourseDetail,
    CourseSummary,
    DetailField,
    EvaluationItem,
    LessonPlanItem,
    LessonPlanSummary,
    Link,
    SearchFormOptions,
    SearchPage,
)

__all__ = [
    "SEARCH_URL",
    "DETAIL_URL_TEMPLATE",
    "parse_search_form",
    "parse_search_form_options",
    "parse_search_results",
    "parse_detail",
    "parse_lesson_plan",
    "parse_evaluation",
    "parse_books",
    "split_known_labels",
    "split_names",
    "form_state_fields",
    "detect_maintenance",
    "normalize_label",
]

_ERROR_TITLE = "共通エラー"

SEARCH_COLUMNS: Sequence[str] = (
    "学部", "学科", "科目名", "教員名", "開講年次", "単位", "開講期", "分野", "科目区分", "必修選択",
)

# 検索フォームのチェックボックス群: 接頭辞 -> search_courses の引数名
CHECKBOX_GROUP_KEYS: dict[str, str] = {
    "cbNEZ_": "year_level",
    "cbTNI_": "credits",
    "cbKKK_": "term",
    "cbBNY_": "graduate_program",
    "cbKKB_": "course_category",
    "cbHSS_": "requirement",
    "cbFOM_": "class_format",
    "cbACT_": "active_learning",
    "cbICT_": "ict",
    "cbLAG_": "language",
    "cbEXP_": "practical",
}

DETAIL_FIELDS: dict[str, str] = {
    "科目名": "course_name",
    "シラバスNO": "syllabus_no",
    "担当教員": "_teachers",
    "開講年次": "year_level",
    "単位": "credits_text",
    "開講期": "term",
    "分野": "field_area",
    "科目区分": "course_category",
    "必修選択の別": "requirement",
    "英文科目名": "english_name",
    "備考": "remarks",
    "授業概要": "summary",
    "授業形態": "class_format",
    "アクティブ・ラーニングの要素": "active_learning",
    "ICTを活用したアクティブ・ラーニング": "ict_active_learning",
    "使用言語": "language",
    "学修到達目標": "learning_goals",
    "ディプロマポリシーとの関連": "diploma_policy",
    "成績評価方法および基準": "evaluation",
    "試験・課題に対するフィードバック方法": "feedback",
    "教科書": "textbooks",
    "参考文献": "references",
    "関連科目": "related_courses",
    "授業評価アンケート実施方法": "survey_method",
    "研究室・メールアドレス": "office_contact",
    "オフィスアワー": "office_hours",
    "授業計画の内容及び時間外学修の内容・時間": "lesson_plan_raw",
    "ホームページ": "homepage",
    "実践的な教育内容": "practical_content",
}
# 年度による項目名の違い(実測: 2024年度は28項目)。旧名 -> 属性
DETAIL_FIELD_ALIASES: dict[str, str] = {
    "アクティブ・ラーニングの形態": "active_learning",  # 2024年度
    # 2024年度は「学修到達目標」と「ディプロマポリシーとの関連」が1項目。推測で分けず別属性に入れる
    "到達目標およびディプロマポリシーとの関連": "learning_goals_and_diploma_policy",
}
LESSON_PLAN_FIELD = "授業計画の内容及び時間外学修の内容・時間"
# 必須項目(いずれかの名前で現れればよい)
DETAIL_REQUIRED: Sequence[tuple[str, ...]] = (
    ("科目名",), ("シラバスNO",), ("担当教員",), ("開講期",),
    ("学修到達目標", "到達目標およびディプロマポリシーとの関連"),
    ("成績評価方法および基準",), (LESSON_PLAN_FIELD,),
)
_MULTILINE_ATTRS = {
    "summary", "learning_goals", "diploma_policy", "learning_goals_and_diploma_policy", "evaluation", "feedback",
    "textbooks", "references", "related_courses", "office_contact", "office_hours", "lesson_plan_raw", "remarks",
    "homepage",
}


# ---------------------------------------------------------------- 共通

def _soup(html: str) -> BeautifulSoup:
    # 検索結果の __VIEWSTATE は数百KBになるので、解析前に値を落として速くする
    html = re.sub(r'(id="__VIEWSTATE"\s+value=")[^"]*(")', r"\1\2", html)
    return BeautifulSoup(html, "html.parser")


def _clean(value: str | None) -> str:
    """1行の正規化。全角スペース(氏名の区切り)は保持する。"""
    if not value:
        return ""
    v = re.sub(r"[ -​\t\r\f\v\xa0]", " ", value)
    v = re.sub(r" {2,}", " ", v)
    return v.strip()


def _clean_lines(value: str | None) -> str:
    """改行構造を保持した正規化(空行も段落区切りとして1行だけ残す)。"""
    if not value:
        return ""
    lines = [_clean(line) for line in value.split("\n")]
    out: list[str] = []
    for line in lines:
        if not line and (not out or not out[-1]):
            continue
        out.append(line)
    while out and not out[-1]:
        out.pop()
    return "\n".join(out)


def normalize_label(text: str) -> str:
    """ラベル照合用の正規化(全角半角・波ダッシュ・空白の揺れを吸収)。"""
    t = unicodedata.normalize("NFKC", text or "")
    t = t.replace("〜", "~").replace("～", "~")
    return re.sub(r"\s+", "", t)


def detect_maintenance(html: str) -> bool:
    """メンテナンス表示らしい応答か(実物未確認のため、検索/詳細の目印が無いときだけ判定)。"""
    if "pnlData" in html or "dropDownListGakubu" in html:
        return False
    return "メンテナンス" in html


def _check_common(html: str, soup: BeautifulSoup) -> None:
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    if _ERROR_TITLE in title:
        raise CourseNotFoundError("公式サイトが共通エラーを返しました")
    if detect_maintenance(html):
        raise MaintenanceWindowError("公式サイトがメンテナンス表示を返しました(毎日 02:00〜07:00 JST は利用不可)")


def form_state_fields(html: str) -> dict[str, str]:
    """ASP.NETフォームの hidden 値(__VIEWSTATE 等)を収集する。"""
    fields: dict[str, str] = {}
    for m in re.finditer(r"<input\b[^>]*>", html):
        tag = m.group(0)
        if not re.search(r'type="hidden"', tag, re.I):
            continue
        name = re.search(r'name="([^"]+)"', tag)
        value = re.search(r'value="([^"]*)"', tag)
        if name:
            fields[html_lib.unescape(name.group(1))] = html_lib.unescape(value.group(1)) if value else ""
    return fields


# ---------------------------------------------------------------- 検索フォーム

def parse_search_form(html: str) -> SearchFormOptions:
    """検索フォーム(sy01000.aspx)から選択肢を読む。コード・ラベルはフォームのものだけを使う。"""
    soup = _soup(html)
    _check_common(html, soup)

    def read_options(name: str) -> tuple[list[tuple[str, str]], str]:
        node = soup.find("select", attrs={"name": name})
        if node is None:
            return [], ""
        opts = [(opt.get("value", ""), opt.get_text(" ", strip=True)) for opt in node.find_all("option")]
        sel = node.find("option", selected=True)
        return opts, (sel.get("value", "") if sel else "")

    faculties, selected = read_options("dropDownListGakubu")
    sorts, _ = read_options("dropDownSort")
    if len(faculties) < 2:
        raise SearchLayoutError("検索フォームの学部選択肢(dropDownListGakubu)を解析できませんでした")

    groups: dict[str, CheckboxGroup] = {}
    departments: list[CheckboxOption] = []
    for inp in soup.find_all("input", attrs={"type": "checkbox"}):
        name = inp.get("name") or ""
        label_node = soup.find("label", attrs={"for": inp.get("id") or name})
        label = _clean(label_node.get_text(" ")) if label_node else ""
        if not label:
            continue
        dm = re.match(r"^cbGKK_([0-9A-Z]+)_(\d+)$", name)
        if dm:
            departments.append(CheckboxOption(field=name, code=dm.group(2), label=label))
            continue
        m = re.match(r"^(cb[A-Z]+_)(\w+)$", name)
        if not m or m.group(1) not in CHECKBOX_GROUP_KEYS:
            continue
        prefix = m.group(1)
        if prefix not in groups:
            groups[prefix] = CheckboxGroup(
                key=CHECKBOX_GROUP_KEYS[prefix], heading=_group_heading(inp), prefix=prefix, options=[]
            )
        groups[prefix].options.append(CheckboxOption(field=name, code=m.group(2), label=label))

    missing = [p for p in ("cbNEZ_", "cbKKK_") if p not in groups]
    if missing:
        raise SearchLayoutError(f"検索フォームのチェックボックス群を解析できませんでした: {missing}")
    return SearchFormOptions(
        faculties=faculties, sorts=sorts, groups=groups, departments=departments, selected_faculty=selected
    )


def _group_heading(inp: Tag) -> str:
    table = inp.find_parent("table", class_=re.compile(r"^SearchChkTbl"))
    if table is None:
        return ""
    head = table.find("td", class_=re.compile(r"listDetailFont"))
    return _clean(head.get_text(" ")) if head else ""


def parse_search_form_options(html: str) -> dict:
    """互換用(旧API): dict 形式で返す。"""
    opts = parse_search_form(html)
    return {
        "faculties": opts.faculties,
        "sorts": opts.sorts,
        "checkbox_labels": {p: {o.label: o.field for o in g.options} for p, g in opts.groups.items()},
    }


# ---------------------------------------------------------------- 検索結果

def _cell_text(td: Tag) -> str:
    node = td.find(attrs={"title": True})
    if node is not None and node.get("title") is not None:
        return _clean(node.get("title"))
    return _clean(td.get_text(" "))


def parse_search_results(html: str) -> SearchPage:
    """検索結果ページを解析する。0件は空、4000件超は SearchTooBroadError。"""
    soup = _soup(html)
    _check_common(html, soup)

    err = soup.find(id="lblError")
    err_text = _clean(err.get_text(" ")) if err else ""
    if err_text:
        if "超えた" in err_text or f"{SEARCH_RESULT_LIMIT}件" in err_text:
            raise SearchTooBroadError(
                f"公式検索の上限({SEARCH_RESULT_LIMIT}件)を超えました。学部・科目名・開講期などで条件を絞ってください。"
                f"(公式の表示: {err_text})"
            )
        if "存在しません" in err_text or "該当" in err_text:
            return SearchPage(total=0, items=[])
        raise UpstreamResponseError(f"公式検索がメッセージを返しました: {err_text}")

    table = soup.find("table", id="gvList")
    kensu = soup.find(id="lblKensu")
    if table is None:
        raise SearchLayoutError("検索結果テーブル(gvList)も、0件/上限超過の表示も見つかりません(HTML構造変化の可能性)")
    header = table.find("tr")
    titles = [_clean(th.get_text(" ")) for th in header.find_all("th", recursive=False)] if header else []
    if titles != list(SEARCH_COLUMNS):
        raise SearchLayoutError(f"検索結果テーブルの見出しが想定と異なります: {titles}")

    items: list[CourseSummary] = []
    for tr in table.find_all("tr", recursive=False)[1:] or table.find_all("tr")[1:]:
        tds = tr.find_all("td", recursive=False)
        if len(tds) != len(SEARCH_COLUMNS):
            continue
        link = tds[2].find("a", href=re.compile(r"syllabusopen"))
        m = re.search(r"syllabusopen\(\s*['\"]?([0-9A-Za-z]+)", html_lib.unescape(link.get("href", ""))) if link else None
        if not m:
            raise SearchLayoutError("検索結果の行からシラバス番号を読み取れませんでした")
        no = m.group(1)
        cells = [_cell_text(td) for td in tds]
        items.append(
            CourseSummary(
                syllabus_no=no,
                academic_year=2000 + int(no[:2]),
                faculty=cells[0],
                department=cells[1],
                course_name=_clean(link.get("title")) or cells[2],
                teachers=split_names(cells[3]),
                year_level=cells[4],
                credits_text=cells[5],
                credits=_parse_credits(cells[5]),
                term=cells[6],
                field_area=cells[7],
                course_category=cells[8],
                requirement=cells[9],
                url=DETAIL_URL_TEMPLATE.format(no=no),
            )
        )

    total = len(items)
    if kensu is not None:
        km = re.search(r"([0-9,]+)\s*件", kensu.get_text(" "))
        if km:
            total = int(km.group(1).replace(",", ""))
    if total != len(items):
        raise SearchLayoutError(f"公式の件数表示({total}件)と解析した行数({len(items)}行)が一致しません")
    return SearchPage(total=total, items=items)


def _parse_credits(text: str) -> float | None:
    m = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)単位", unicodedata.normalize("NFKC", text or "").strip())
    return float(m.group(1)) if m else None


def split_names(raw: str) -> list[str]:
    """教員名の分割。区切りは実測の「，」「、」「;」「；」のみ(氏名内の空白は保持)。"""
    raw = (raw or "").strip()
    if not raw:
        return []
    parts = [_clean(c) for c in re.split(r"[，、;；]", raw)]
    return [p for p in parts if p] or [raw]


# 旧名(互換)
_split_names = split_names


# ---------------------------------------------------------------- 詳細

def _td_value(td: Tag) -> tuple[str, list[Link]]:
    links = [
        Link(text=_clean(a.get_text(" ")), url=a.get("href"))
        for a in td.find_all("a")
        if a.get("href")
    ]
    for br in td.find_all("br"):
        br.replace_with(NavigableString("\n"))
    return _clean_lines(td.get_text("")), links


def parse_detail(html: str, syllabus_no: str, url: str | None = None) -> CourseDetail:
    """詳細ページ(SY01010.aspx)を解析する。"""
    soup = _soup(html)
    title_text = soup.title.get_text(" ", strip=True) if soup.title else ""
    if _ERROR_TITLE in title_text:
        raise CourseNotFoundError(f"シラバス番号 {syllabus_no} は公開データとして存在しません(共通エラー)")
    if detect_maintenance(html):
        raise MaintenanceWindowError("公式サイトがメンテナンス表示を返しました(毎日 02:00〜07:00 JST は利用不可)")
    panel = soup.find(id="pnlData")
    if panel is None:
        raise DetailLayoutError("詳細ページの本体(pnlData)が見つかりません(HTML構造変化の可能性)")

    nendo = soup.find(id="lblNendoSyllabus")
    ym = re.search(r"(\d{4})年度", nendo.get_text(" ") if nendo else "")
    if not ym:
        raise DetailLayoutError("年度表示(lblNendoSyllabus)から年度を読み取れませんでした")
    academic_year = int(ym.group(1))

    fields: list[DetailField] = []
    values: dict[str, str] = {}
    links: dict[str, list[Link]] = {}
    for th in panel.find_all("th"):
        name = re.sub(r"\s+", "", th.get_text(""))
        td = th.find_next_sibling("td")
        if not name or td is None:
            continue
        value, td_links = _td_value(td)
        fields.append(DetailField(name=name, value=value, links=td_links))
        if name not in values:
            values[name] = value
            links[name] = td_links

    missing = ["/".join(alts) for alts in DETAIL_REQUIRED if not any(a in values for a in alts)]
    if missing:
        raise DetailLayoutError("詳細ページの必須項目が見つかりません(HTML構造変化の可能性): " + ", ".join(missing))
    page_no = values["シラバスNO"].strip()
    if page_no != syllabus_no:
        raise DetailLayoutError(f"シラバスNOが一致しません: 要求={syllabus_no}, ページ={page_no!r}")
    if 2000 + int(page_no[:2]) != academic_year:
        raise DetailLayoutError(
            f"年度の一致確認に失敗: 年度表示={academic_year}, シラバス番号={page_no[:2]}"
        )

    one_line = {k: _clean(v.replace("\n", " ")) for k, v in values.items()}
    kw: dict = {}
    for name, attr in list(DETAIL_FIELDS.items()) + list(DETAIL_FIELD_ALIASES.items()):
        if attr.startswith("_"):
            continue
        if name in values and not kw.get(attr):  # 現行名を優先し、無いときだけ旧名を使う
            kw[attr] = values[name] if attr in _MULTILINE_ATTRS else one_line[name]
        else:
            kw.setdefault(attr, "")
    kw["syllabus_no"] = page_no

    preamble, plan = parse_lesson_plan(values[LESSON_PLAN_FIELD])
    active_items = split_known_labels(kw.get("active_learning", ""), ACTIVE_LEARNING_LABELS)
    practical_raw = one_line.get("実践的な教育内容", "")
    practical_items = split_known_labels(practical_raw, PRACTICAL_LABELS)
    if practical_raw in ("-", "－", "該当なし"):
        practical_items, has_practitioner = [], False
    elif practical_items is not None:
        has_practitioner = PRACTITIONER_LABEL in practical_items
    else:
        has_practitioner = None

    cur = soup.find(id="lnkCurTree")
    notices = [
        _clean(td.get_text(" "))
        for td in soup.find_all("td", style=re.compile(r"color:\s*red", re.I))
        if _clean(td.get_text(" "))
    ]
    return CourseDetail(
        **kw,
        academic_year=academic_year,
        teachers=split_names(one_line.get("担当教員", "")),
        credits=_parse_credits(one_line.get("単位", "")),
        url=url or DETAIL_URL_TEMPLATE.format(no=page_no),
        active_learning_items=active_items,
        evaluation_items=parse_evaluation(values.get("成績評価方法および基準", "")),
        textbook_list=parse_books(values.get("教科書", "")),
        reference_list=parse_books(values.get("参考文献", "")),
        lesson_plan_preamble=preamble,
        lesson_plan=plan,
        lesson_plan_summary=_plan_summary(plan),
        homepage_links=links.get("ホームページ", []),
        practical_content_items=practical_items,
        has_practitioner_teacher=has_practitioner,
        curriculum_url=(cur.get("href") or "") if cur is not None else "",
        page_notices=notices,
        fields=fields,
        unknown_fields=[f.name for f in fields if f.name not in DETAIL_FIELDS and f.name not in DETAIL_FIELD_ALIASES],
        fetched_at=datetime.now(timezone.utc),
    )


# 「第N回」は行頭・半角数字・直後が空白(または行末)のときだけ回の始まりとみなす。
# 本文中の「第１回目では…」「第1回目の講義」を誤認しないため。
_SESSION_RE = re.compile(r"^第([0-9]{1,2})回(?:[ 　 -​\t]+(.*))?$")
_PREP_RE = re.compile(r"^予習内容[：:]\s*(.*)$")
_REVIEW_RE = re.compile(r"^復習内容[：:]\s*(.*)$")
_MINUTES_RE = re.compile(r"[(（]\s*([0-9０-９]+)\s*分\s*[)）]")


def _minutes(text: str) -> int | None:
    found = _MINUTES_RE.findall(text)
    if len(found) != 1:
        return None
    return int(unicodedata.normalize("NFKC", found[0]))


def parse_lesson_plan(raw_text: str) -> tuple[str, list[LessonPlanItem] | None]:
    """授業計画の構造化。戻り値は (前置き, 各回)。「第N回」形式でなければ各回は None。"""
    lines = (raw_text or "").split("\n")
    starts = [i for i, ln in enumerate(lines) if _SESSION_RE.match(ln.strip())]
    if not starts:
        return "", None
    preamble = _clean_lines("\n".join(lines[: starts[0]]))
    items: list[LessonPlanItem] = []
    for idx, start in enumerate(starts):
        end = starts[idx + 1] if idx + 1 < len(starts) else len(lines)
        block = [ln.strip() for ln in lines[start:end]]
        m = _SESSION_RE.match(block[0])
        number = int(m.group(1))
        theme = _clean(m.group(2) or "")
        content: list[str] = []
        prep: list[str] = []
        review: list[str] = []
        mode = "content"
        for ln in block[1:]:
            if not ln:
                continue
            pm, rm = _PREP_RE.match(ln), _REVIEW_RE.match(ln)
            if pm and mode != "prep" and not prep:
                mode = "prep"
                ln = pm.group(1)
            elif rm and mode != "review" and not review:
                mode = "review"
                ln = rm.group(1)
            {"content": content, "prep": prep, "review": review}[mode].append(_clean(ln))
        prep_text = "\n".join(x for x in prep if x)
        review_text = "\n".join(x for x in review if x)
        items.append(
            LessonPlanItem(
                session=f"第{number}回",
                number=number,
                theme=theme,
                content=[c for c in content if c],
                preparation=prep_text,
                preparation_minutes=_minutes(prep_text),
                review=review_text,
                review_minutes=_minutes(review_text),
                raw=_clean_lines("\n".join(block)),
            )
        )
    return preamble, items


def _plan_summary(plan: list[LessonPlanItem] | None) -> LessonPlanSummary | None:
    if not plan:
        return None
    return LessonPlanSummary(
        sessions=len(plan),
        preparation_minutes_total=sum(i.preparation_minutes or 0 for i in plan),
        review_minutes_total=sum(i.review_minutes or 0 for i in plan),
        sessions_without_minutes=sum(1 for i in plan if i.preparation_minutes is None or i.review_minutes is None),
    )


_EVAL_RE = re.compile(r"^(.*?)[\s　]*([0-9０-９]+(?:[.．][0-9０-９]+)?)\s*[%％]$")


def parse_evaluation(text: str) -> list[EvaluationItem] | None:
    """「項目 N%」の行の並びなら構造化。1行でも形が違えば None(原文を見る)。"""
    lines = [ln.strip() for ln in (text or "").split("\n") if ln.strip()]
    if not lines:
        return None
    out: list[EvaluationItem] = []
    for ln in lines:
        m = _EVAL_RE.match(ln)
        if not m or not m.group(1).strip():
            return None
        out.append(EvaluationItem(method=_clean(m.group(1)), percent=float(unicodedata.normalize("NFKC", m.group(2)))))
    return out


_BOOK_RE = re.compile(r"^\[ISBN\]\s*([0-9Xx-]{10,17})\s*『(.+)』\s*(?:[(（](.*)[)）])?\s*$")


def parse_books(text: str) -> BookList | None:
    """「[ISBN]978… 『書名』 (著者, 出版社 : 年)」の行を構造化。それ以外の行は notes に原文で残す。"""
    lines = [ln.strip() for ln in (text or "").split("\n") if ln.strip()]
    if not lines:
        return None
    result = BookList()
    for ln in lines:
        m = _BOOK_RE.match(ln)
        if not m:
            result.notes.append(ln)
            continue
        info = (m.group(3) or "").strip()
        year = None
        rest = info
        ym = re.search(r"\s*:\s*(\d{4})\s*$", info)
        if ym:
            year = int(ym.group(1))
            rest = info[: ym.start()]
        authors = publisher = ""
        parts = [p.strip() for p in rest.rsplit(",", 1)] if "," in rest else []
        if len(parts) == 2 and all(parts):
            authors, publisher = parts
        result.items.append(
            BookItem(isbn=m.group(1), title=m.group(2).strip(), info=info, authors=authors, publisher=publisher, year=year)
        )
    return result


def split_known_labels(text: str, labels: Sequence[str]) -> list[str] | None:
    """「ラベルA・ラベルB」を既知ラベルで分割。全体を既知ラベルで覆えなければ None。"""
    text = (text or "").strip()
    if not text:
        return []
    ordered = sorted(labels, key=len, reverse=True)
    out: list[str] = []
    pos = 0
    while pos < len(text):
        for label in ordered:
            if text.startswith(label, pos):
                out.append(label)
                pos += len(label)
                break
        else:
            return None
        if pos < len(text):
            if text[pos] != "・":
                return None
            pos += 1
    return out
