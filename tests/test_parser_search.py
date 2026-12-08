"""検索フォーム・検索結果の解析(オフライン, 2026-12-08 の実物 fixture)。"""

from __future__ import annotations

import pytest

from kindai_syllabus_mcp.errors import (
    CourseNotFoundError,
    MaintenanceWindowError,
    SearchLayoutError,
    SearchTooBroadError,
    UpstreamResponseError,
)
from kindai_syllabus_mcp.parser import (
    form_state_fields,
    normalize_label,
    parse_search_form,
    parse_search_form_options,
    parse_search_results,
    split_names,
)

from .conftest import load_fixture


# ---------------------------------------------------------------- フォーム

def test_form_has_all_twelve_groups_with_headings() -> None:
    opts = parse_search_form(load_fixture("search_form.html"))
    headings = {p: g.heading for p, g in opts.groups.items()}
    assert headings == {
        "cbNEZ_": "開講年次",
        "cbTNI_": "単位",
        "cbKKK_": "開講期",
        "cbBNY_": "分野",
        "cbKKB_": "科目区分",
        "cbHSS_": "必修選択",
        "cbFOM_": "授業形態",
        "cbACT_": "アクティブ・ラーニングの要素",
        "cbICT_": "ICTを活用したアクティブ・ラーニング",
        "cbLAG_": "使用言語",
        "cbEXP_": "実践的な教育内容",
    }
    sizes = {p: len(g.options) for p, g in opts.groups.items()}
    assert sizes == {
        "cbNEZ_": 15, "cbTNI_": 18, "cbKKK_": 18, "cbBNY_": 4, "cbKKB_": 25, "cbHSS_": 7,
        "cbFOM_": 6, "cbACT_": 9, "cbICT_": 3, "cbLAG_": 5, "cbEXP_": 5,
    }


def test_form_year_level_and_credit_codes_are_four_digits_ending_in_zero() -> None:
    """kinsira は 1年次=cbNEZ_0001 を送るが、実在するのは cbNEZ_0010(存在しない名前は公式が黙って無視)。"""
    opts = parse_search_form(load_fixture("search_form.html"))
    nez = {o.label: o.field for o in opts.groups["cbNEZ_"].options}
    assert nez["1年次"] == "cbNEZ_0010"
    assert nez["1～4年次"] == "cbNEZ_0090"
    tni = {o.label: o.field for o in opts.groups["cbTNI_"].options}
    assert tni["2単位"] == "cbTNI_0020"
    assert tni["0．5単位"] == "cbTNI_0150"
    kkk = {o.label: o.field for o in opts.groups["cbKKK_"].options}
    assert kkk["前期"] == "cbKKK_009" and kkk["後期"] == "cbKKK_010"


def test_form_faculties_and_sorts() -> None:
    opts = parse_search_form(load_fixture("search_form.html"))
    fac = dict(opts.faculties)
    assert len([c for c in fac if c]) == 40
    assert fac["11N"] == "情報学部" and fac["Z26"] == "ランゲージハブ" and fac["Z28"] == "留学生用科目"
    assert opts.sorts == [("001", ""), ("002", "学科順"), ("003", "科目順"), ("004", "氏名順")]
    assert opts.departments == []  # 学科は学部選択の postback 後にだけ出る


def test_postback_form_has_departments() -> None:
    opts = parse_search_form(load_fixture("search_form_11N.html"))
    assert opts.selected_faculty == "11N"
    assert [(d.field, d.label) for d in opts.departments] == [
        ("cbGKK_11N_001", "情報学科"),
        ("cbGKK_11N_002", "共通教養科目"),
        ("cbGKK_11N_003", "外国人特例科目"),
    ]


def test_form_state_fields_include_aspnet_hidden_values() -> None:
    fields = form_state_fields(load_fixture("search_form.html"))
    # 初回表示には __EVENTTARGET の hidden が無い(送信側で常に補う)
    for k in ("__VIEWSTATE", "__VIEWSTATEGENERATOR", "__EVENTVALIDATION"):
        assert k in fields
    assert len(fields["__VIEWSTATE"]) > 1000


def test_legacy_options_dict_is_kept() -> None:
    legacy = parse_search_form_options(load_fixture("search_form.html"))
    assert legacy["checkbox_labels"]["cbKKK_"]["前期"] == "cbKKK_009"


def test_form_layout_change_is_detected() -> None:
    html = load_fixture("search_form.html").replace("dropDownListGakubu", "ddlFaculty")
    with pytest.raises(SearchLayoutError):
        parse_search_form(html)


def test_normalize_label_absorbs_width_and_wave_dash() -> None:
    assert normalize_label("1~4年次") == normalize_label("1～4年次")
    assert normalize_label("0.5単位") == normalize_label("0．5単位")


# ---------------------------------------------------------------- 結果

def test_results_rows_and_official_count() -> None:
    page = parse_search_results(load_fixture("search_results.html"))
    assert page.total == 8 and len(page.items) == 8
    first = page.items[0]
    assert first.syllabus_no == "2611N00213"
    assert first.academic_year == 2026
    assert (first.faculty, first.department, first.course_name) == ("情報学部", "情報学科", "ＡＩプログラミング")
    assert first.teachers == ["吉原　和明"]
    assert (first.year_level, first.credits_text, first.credits, first.term) == ("1年次", "2単位", 2.0, "後期")
    assert (first.course_category, first.requirement, first.field_area) == ("専門科目", "選択科目", "")
    assert first.url.endswith("SY01010.aspx?syllabusno=2611N00213")


def test_results_multiple_teachers_are_split() -> None:
    page = parse_search_results(load_fixture("search_results.html"))
    row = next(i for i in page.items if i.syllabus_no == "2611N00015")
    assert row.teachers[0] == "須藤　秀紹" and len(row.teachers) == 8


def test_zero_hits_is_empty_not_layout_error() -> None:
    """元実装はここで SearchLayoutError(「HTML構造変化」)を出していた。"""
    page = parse_search_results(load_fixture("search_no_hit.html"))
    assert page.total == 0 and page.items == []


def test_over_4000_is_too_broad_error() -> None:
    with pytest.raises(SearchTooBroadError) as ei:
        parse_search_results(load_fixture("search_too_many.html"))
    assert "4000" in str(ei.value)


def test_unknown_error_message_is_reported() -> None:
    html = load_fixture("search_no_hit.html").replace("検索結果：該当するシラバスは存在しませんでした。", "システムエラー")
    with pytest.raises(UpstreamResponseError):
        parse_search_results(html)


def test_missing_table_and_message_is_layout_error() -> None:
    html = load_fixture("search_results.html").replace('id="gvList"', 'id="gvOther"')
    with pytest.raises(SearchLayoutError):
        parse_search_results(html)


def test_header_change_is_layout_error() -> None:
    html = load_fixture("search_results.html").replace('<th scope="col">開講期</th>', '<th scope="col">学期</th>')
    with pytest.raises(SearchLayoutError):
        parse_search_results(html)


def test_count_mismatch_is_layout_error() -> None:
    html = load_fixture("search_results.html").replace("データ件数 : 8件", "データ件数 : 9件")
    with pytest.raises(SearchLayoutError):
        parse_search_results(html)


def test_error_page_and_maintenance_page() -> None:
    with pytest.raises(CourseNotFoundError):
        parse_search_results(load_fixture("error.html"))
    with pytest.raises(MaintenanceWindowError):
        parse_search_results("<html><head><title>メンテナンス中</title></head><body>メンテナンス中です</body></html>")


def test_split_names() -> None:
    assert split_names("谷口　義明，溝渕　昭二") == ["谷口　義明", "溝渕　昭二"]
    assert split_names("森山 ますみ") == ["森山 ますみ"]
    assert split_names("") == []
