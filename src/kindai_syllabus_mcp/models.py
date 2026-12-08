"""データモデル。

- 検索結果: CourseSummary
- 詳細取得: CourseDetail (= CourseSummary + 詳細項目 + 構造化した項目)

方針: 取得できない項目は推測しない。原文(文字列)は必ず残し、構造化は
書式が確実に読み取れたときだけ埋める(読み取れなければ None)。
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class CourseSummary(BaseModel):
    """検索結果1行分(gvList の10列)。"""

    syllabus_no: str = Field(description="シラバス番号 (例: 2611N00215)")
    academic_year: int = Field(description="年度 (シラバス番号先頭2桁。2611N00215なら2026)")
    faculty: str = Field(default="", description="学部")
    department: str = Field(default="", description="学科")
    course_name: str = Field(default="", description="科目名")
    teachers: list[str] = Field(default_factory=list, description="担当教員")
    year_level: str = Field(default="", description="開講年次 (公式表記そのまま)")
    credits_text: str = Field(default="", description="単位 (公式表記そのまま。例「2単位」)")
    credits: Optional[float] = Field(default=None, description="単位数(「N単位」と読めたときだけ。それ以外は null)")
    term: str = Field(default="", description="開講期 (例「前期」「1セメスター」)")
    field_area: str = Field(default="", description="分野 (大学院の課程など)")
    course_category: str = Field(default="", description="科目区分")
    requirement: str = Field(default="", description="必修選択の別")
    url: str = Field(default="", description="公式詳細ページURL")


class LessonPlanItem(BaseModel):
    """授業計画の1回分。原文(raw)を必ず保持する。"""

    session: str = Field(description="回 (例「第1回」)")
    number: int = Field(description="回の番号")
    theme: str = Field(default="", description="テーマ")
    content: list[str] = Field(default_factory=list, description="内容行")
    preparation: str = Field(default="", description="予習内容")
    preparation_minutes: Optional[int] = Field(default=None, description="予習時間(分)。「(N分)」が1つだけ書かれているときのみ")
    review: str = Field(default="", description="復習内容")
    review_minutes: Optional[int] = Field(default=None, description="復習時間(分)。「(N分)」が1つだけ書かれているときのみ")
    raw: str = Field(default="", description="当該回の原文")


class LessonPlanSummary(BaseModel):
    sessions: int
    preparation_minutes_total: int = Field(description="時間が読み取れた回の予習時間の合計(分)")
    review_minutes_total: int = Field(description="時間が読み取れた回の復習時間の合計(分)")
    sessions_without_minutes: int = Field(description="予習か復習の時間が読み取れなかった回の数")


class EvaluationItem(BaseModel):
    method: str = Field(description="評価項目(原文)")
    percent: float = Field(description="割合(%)")


class BookItem(BaseModel):
    isbn: str = ""
    title: str = ""
    info: str = Field(default="", description="括弧内の原文(著者, 出版社 : 年)")
    authors: str = Field(default="", description="著者(括弧内が「著者, 出版社」の形のときのみ)")
    publisher: str = Field(default="", description="出版社(同上)")
    year: Optional[int] = None


class BookList(BaseModel):
    items: list[BookItem] = Field(default_factory=list, description="[ISBN]付きで書式どおりに読めた本")
    notes: list[str] = Field(default_factory=list, description="それ以外の行(原文)")


class Link(BaseModel):
    text: str = ""
    url: str


class DetailField(BaseModel):
    name: str = Field(description="詳細ページの項目名(公式表記)")
    value: str = Field(description="値(改行は \\n)")
    links: list[Link] = Field(default_factory=list)


class CourseDetail(CourseSummary):
    """詳細ページ(SY01010.aspx)の取得結果。2025・2026年度は29項目、2024年度は28項目(2026-12実測)。"""

    english_name: str = Field(default="", description="英文科目名")
    remarks: str = Field(default="", description="備考")
    summary: str = Field(default="", description="授業概要")
    class_format: str = Field(default="", description="授業形態")
    active_learning: str = Field(default="", description="アクティブ・ラーニングの要素(原文)")
    active_learning_items: Optional[list[str]] = Field(default=None, description="同(既知の選択肢に分割できたときのみ)")
    ict_active_learning: str = Field(default="", description="ICTを活用したアクティブ・ラーニング")
    language: str = Field(default="", description="使用言語")
    learning_goals: str = Field(default="", description="学修到達目標")
    diploma_policy: str = Field(default="", description="ディプロマポリシーとの関連")
    learning_goals_and_diploma_policy: str = Field(
        default="",
        description="到達目標およびディプロマポリシーとの関連(2024年度の様式。1項目のため分割しない)",
    )
    evaluation: str = Field(default="", description="成績評価方法および基準(原文)")
    evaluation_items: Optional[list[EvaluationItem]] = Field(
        default=None, description="同(全行が「項目 N%」の形のときのみ)"
    )
    feedback: str = Field(default="", description="試験・課題に対するフィードバック方法")
    textbooks: str = Field(default="", description="教科書(原文)")
    textbook_list: Optional[BookList] = Field(default=None, description="教科書の構造化")
    references: str = Field(default="", description="参考文献(原文)")
    reference_list: Optional[BookList] = Field(default=None, description="参考文献の構造化")
    related_courses: str = Field(default="", description="関連科目")
    survey_method: str = Field(default="", description="授業評価アンケート実施方法")
    office_contact: str = Field(default="", description="研究室・メールアドレス")
    office_hours: str = Field(default="", description="オフィスアワー")
    lesson_plan_raw: str = Field(default="", description="授業計画の原文")
    lesson_plan_preamble: str = Field(default="", description="第1回より前に書かれた共通の説明")
    lesson_plan: Optional[list[LessonPlanItem]] = Field(
        default=None, description="授業計画の構造化(「第N回」形式で書かれていないときは null。原文を参照)"
    )
    lesson_plan_summary: Optional[LessonPlanSummary] = None
    homepage: str = Field(default="", description="ホームページ(文字)")
    homepage_links: list[Link] = Field(default_factory=list, description="ホームページ欄のリンク")
    practical_content: str = Field(default="", description="実践的な教育内容(原文)")
    practical_content_items: Optional[list[str]] = Field(default=None, description="同(既知の選択肢に分割できたときのみ)")
    has_practitioner_teacher: Optional[bool] = Field(
        default=None,
        description="「実務経験がある教員が行う授業」に該当するか(実践的な教育内容から判定。読めなければ null)",
    )
    curriculum_url: str = Field(default="", description="学部・学科の教育方針/カリキュラムツリーへのリンク")
    page_notices: list[str] = Field(default_factory=list, description="ページ上部のお知らせ(原文)")
    fields: list[DetailField] = Field(default_factory=list, description="詳細ページの全項目(順序どおり。未知の項目も含む)")
    unknown_fields: list[str] = Field(default_factory=list, description="既知の29項目以外に現れた項目名")
    fetched_at: datetime = Field(description="取得日時(UTC)")
    cached: bool = Field(default=False, description="キャッシュから返したか")
    stale: bool = Field(default=False, description="有効期限切れのキャッシュを返したか(メンテナンス中など)")


class CheckboxOption(BaseModel):
    field: str = Field(description="フォームの name (例 cbNEZ_0010)")
    code: str = Field(description="接頭辞を除いたコード (例 0010)")
    label: str


class CheckboxGroup(BaseModel):
    key: str = Field(description="search_courses の引数名")
    heading: str = Field(description="フォーム上の見出し")
    prefix: str
    options: list[CheckboxOption]


class SearchFormOptions(BaseModel):
    faculties: list[tuple[str, str]] = Field(default_factory=list, description="(code, 学部名)")
    sorts: list[tuple[str, str]] = Field(default_factory=list, description="(code, ソート名)")
    groups: dict[str, CheckboxGroup] = Field(default_factory=dict, description="prefix -> 群")
    departments: list[CheckboxOption] = Field(default_factory=list, description="学部選択後に出る学科")
    selected_faculty: str = ""


class SearchPage(BaseModel):
    """公式検索1回分の結果(全件)。"""

    total: int
    items: list[CourseSummary]
