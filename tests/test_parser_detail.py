"""詳細ページ(SY01010)解析のテスト(オフライン)。"""

from __future__ import annotations

import pytest

from kindai_syllabus_mcp.errors import CourseNotFoundError, DetailLayoutError, MaintenanceWindowError
from kindai_syllabus_mcp.parser import (
    DETAIL_FIELDS,
    parse_books,
    parse_detail,
    parse_evaluation,
    parse_lesson_plan,
    split_known_labels,
)
from kindai_syllabus_mcp.constants import ACTIVE_LEARNING_LABELS

from .conftest import load_fixture

ALL_SAMPLES = [
    ("detail_web.html", "2611N00215"),
    ("detail_eng.html", "2611100030"),
    ("detail_2611N00015.html", "2611N00015"),
    ("detail_2623200110.html", "2623200110"),
    ("detail_2641100077.html", "2641100077"),
    ("detail_2611900002.html", "2611900002"),
    ("detail_2611M00650.html", "2611M00650"),
    ("detail_2511N00015.html", "2511N00015"),
]


@pytest.mark.parametrize("fixture,no", ALL_SAMPLES)
def test_every_sample_has_the_same_29_fields(fixture: str, no: str) -> None:
    d = parse_detail(load_fixture(fixture), no)
    assert [f.name for f in d.fields] == list(DETAIL_FIELDS)
    assert d.unknown_fields == []
    assert d.syllabus_no == no
    assert d.url.endswith(f"syllabusno={no}")
    assert d.curriculum_url.startswith("https://www.kindai.ac.jp/")


def test_basic_fields_original_fixture() -> None:
    d = parse_detail(load_fixture("detail_web.html"), "2611N00215")
    assert (d.academic_year, d.course_name, d.teachers) == (2026, "アプリケーション開発実習１", ["大谷　雅之"])
    assert (d.year_level, d.credits_text, d.credits, d.term) == ("1年次", "1単位", 1.0, "後期")
    assert d.english_name == "Application Development Practicum 1"
    assert d.class_format == "メディア授業（全授業回）"
    assert d.summary.startswith("本授業では、Appleのプログラミング言語 Swift")
    assert d.lesson_plan and d.lesson_plan[0].theme == "ガイダンス・開発環境の構築"
    assert d.lesson_plan[0].preparation_minutes == 30 and d.lesson_plan[0].review_minutes == 150


def test_lesson_plan_does_not_split_on_dai1kaime_in_body() -> None:
    """本文の「第１回目では…」を回の区切りと誤認しない(元実装は16回になった)。"""
    d = parse_detail(load_fixture("detail_2611N00015.html"), "2611N00015")
    assert d.lesson_plan is not None
    assert [i.number for i in d.lesson_plan] == list(range(1, 16))
    assert "第１回目では様々な説明" in " ".join(d.lesson_plan[0].content)


def test_multiline_preparation_keeps_minutes() -> None:
    d = parse_detail(load_fixture("detail_2611N00015.html"), "2611N00015")
    second = d.lesson_plan[1]
    assert second.theme == "UNIX の基礎 (1)"
    assert second.preparation.endswith("実際に動作を試してみる．(90分)")
    assert second.preparation_minutes == 90 and second.review_minutes == 90
    s = d.lesson_plan_summary
    assert s is not None and s.sessions == 15


def test_preamble_and_thirty_sessions() -> None:
    d = parse_detail(load_fixture("detail_2623200110.html"), "2623200110")
    assert d.lesson_plan_preamble.startswith("授業時間外に必要な学修")
    assert len(d.lesson_plan) == 30
    assert (d.field_area, d.term, d.year_level) == ("後期課程", "通年", "1～3年次")
    assert d.has_practitioner_teacher is False
    assert d.practical_content_items == ["学外でのインターンシップや実習、研修を授業の一環として位置付けている授業"]


def test_correspondence_course_plan_is_not_forced_into_sessions() -> None:
    d = parse_detail(load_fixture("detail_2641100077.html"), "2641100077")
    assert d.lesson_plan is None and d.lesson_plan_summary is None
    assert d.lesson_plan_raw.startswith("外国語に強くなるには")
    assert d.class_format == "通信授業（通信教育部）"
    assert d.term == ""  # 公式が空欄 → 推測しない
    assert d.evaluation_items[0].percent == 100


def test_medical_numbered_list_is_kept_raw() -> None:
    d = parse_detail(load_fixture("detail_2611900002.html"), "2611900002")
    assert d.lesson_plan is None
    assert "1. Introduction to global health" in d.lesson_plan_raw
    assert [e.percent for e in d.evaluation_items] == [20, 20, 60]
    assert d.homepage_links and d.homepage_links[0].url == "https://www.med.kindai.ac.jp/hygie/"


def test_english_course_links_practitioner_and_active_learning() -> None:
    d = parse_detail(load_fixture("detail_2611M00650.html"), "2611M00650")
    assert d.language == "英語"
    assert d.homepage == "近畿大学国際学部"
    assert d.homepage_links[0].url == "https://www.kindai.ac.jp/international-studies/"
    assert d.has_practitioner_teacher is True
    assert d.active_learning_items == ["ディスカッション、ディベート", "グループワーク", "プレゼンテーション", "実験・実習科目"]
    assert [(e.method, e.percent) for e in d.evaluation_items] == [
        ("Classwork and Participation", 45), ("Homework", 45), ("Attitude", 10)
    ]
    assert d.diploma_policy.startswith("This course directly relates")


def test_textbooks_with_isbn_are_structured() -> None:
    d = parse_detail(load_fixture("detail_2611N00015.html"), "2611N00015")
    tb = d.textbook_list
    assert tb.items[0].isbn == "9784764904958"
    assert tb.items[0].title == "オブジェクト指向Javaプログラミング入門 第2版"
    assert tb.items[0].publisher == "近代科学社" and tb.items[0].year == 2018
    assert tb.notes[0] == "【留意事項】"
    assert len(d.reference_list.items) == 4


def test_past_year_page() -> None:
    d = parse_detail(load_fixture("detail_2511N00015.html"), "2511N00015")
    assert d.academic_year == 2025 and d.course_name == "プログラミング基礎１"


def test_emails_are_redacted_in_fixtures() -> None:
    d = parse_detail(load_fixture("detail_2611N00015.html"), "2611N00015")
    assert "伏せています" in d.office_contact
    d2 = parse_detail(load_fixture("detail_web.html"), "2611N00215")
    assert d2.office_contact.endswith("(メールアドレスはfixtureでは伏せています)")


def test_no_email_address_remains_in_any_fixture() -> None:
    """公開リポジトリに教員のアドレスを残さない(make_fixtures.py と同じ検出パターン)。"""
    import re
    from pathlib import Path

    email = re.compile(
        r"[A-Za-z0-9._%+-]+\s*(?:@|＠|\s+at\s+|\[at\]|\(at\)|＜at＞)\s*[A-Za-z0-9-]+(?:\s*\.\s*[A-Za-z0-9-]+)+",
        re.IGNORECASE,
    )
    fixtures = Path(__file__).parent / "fixtures"
    found = {p.name: email.findall(p.read_text(encoding="utf-8")) for p in sorted(fixtures.glob("*.html"))}
    assert {k: v for k, v in found.items() if v} == {}


def test_page_notice_is_captured() -> None:
    d = parse_detail(load_fixture("detail_2611N00015.html"), "2611N00015")
    assert any("MILE" in n for n in d.page_notices)


# ---------------------------------------------------------------- 失敗系

def test_error_page_is_not_found() -> None:
    with pytest.raises(CourseNotFoundError):
        parse_detail(load_fixture("error.html"), "9999Z99999")


def test_missing_required_heading_is_layout_error() -> None:
    html = load_fixture("detail_web.html").replace("成績評価方法および基準", "成績評価基準", 1)
    with pytest.raises(DetailLayoutError):
        parse_detail(html, "2611N00215")


def test_number_mismatch_is_rejected() -> None:
    html = load_fixture("detail_web.html").replace("2611N00215", "2611N00999")
    with pytest.raises(DetailLayoutError):
        parse_detail(html, "2611N00215")


def test_year_mismatch_is_rejected() -> None:
    html = load_fixture("detail_web.html").replace("2026年度シラバス", "2025年度シラバス")
    with pytest.raises(DetailLayoutError):
        parse_detail(html, "2611N00215")


def test_unknown_heading_is_preserved_not_dropped() -> None:
    html = load_fixture("detail_web.html").replace("\nホームページ\n", "\n履修上の注意\n", 1)
    d = parse_detail(html, "2611N00215")
    assert d.unknown_fields == ["履修上の注意"]
    assert d.homepage == ""  # 既知項目としては無い → 空のまま
    assert any(f.name == "履修上の注意" for f in d.fields)


def test_maintenance_page_detected() -> None:
    with pytest.raises(MaintenanceWindowError):
        parse_detail("<html><body>ただいまメンテナンス中です</body></html>", "2611N00215")


# ---------------------------------------------------------------- 部品

def test_lesson_plan_without_sessions() -> None:
    assert parse_lesson_plan("集中講義で実施します。") == ("", None)
    assert parse_lesson_plan("") == ("", None)


def test_minutes_ambiguous_is_none() -> None:
    _, plan = parse_lesson_plan("第1回 a\n予習内容：x(30分) y(20分)\n復習内容：なし")
    assert plan[0].preparation_minutes is None and plan[0].review_minutes is None


def test_evaluation_with_free_text_line_is_none() -> None:
    assert parse_evaluation("レポート 50%\n※出席は評価しない") is None
    assert parse_evaluation("") is None
    assert parse_evaluation("「定期試験」又は、「最終レポート課題」 70%")[0].percent == 70


def test_books_without_isbn_are_notes() -> None:
    b = parse_books("担当教員の指示に従う．")
    assert b.items == [] and b.notes == ["担当教員の指示に従う．"]
    b2 = parse_books("[ISBN]9784766821482 『輸出入と信用状取引』 (経済法令研究会)")
    assert b2.items[0].publisher == "" and b2.items[0].info == "経済法令研究会"  # 著者か出版社か判別できない


def test_split_known_labels_requires_full_cover() -> None:
    assert split_known_labels("実験・実習科目", ACTIVE_LEARNING_LABELS) == ["実験・実習科目"]
    assert split_known_labels("グループワーク・未知の要素", ACTIVE_LEARNING_LABELS) is None
    assert split_known_labels("", ACTIVE_LEARNING_LABELS) == []


def test_2024_format_with_merged_and_renamed_headings() -> None:
    """2024年度は28項目。「アクティブ・ラーニングの形態」と「到達目標およびディプロマポリシーとの関連」(実測)。"""
    d = parse_detail(load_fixture("detail_2411N00015.html"), "2411N00015")
    names = [f.name for f in d.fields]
    assert len(names) == 28
    assert "到達目標およびディプロマポリシーとの関連" in names and "学修到達目標" not in names
    assert d.academic_year == 2024
    assert d.learning_goals_and_diploma_policy != ""
    assert d.learning_goals == "" and d.diploma_policy == ""  # 1項目を推測で分けない
    assert d.active_learning != "" and d.active_learning_items is not None
    assert d.unknown_fields == []
    assert d.lesson_plan is not None and len(d.lesson_plan) == 15
