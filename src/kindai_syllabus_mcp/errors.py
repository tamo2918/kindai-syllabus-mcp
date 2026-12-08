"""例外クラス。

公式サイトのHTML構造が変わった場合に誤った結果を返さないため、
解析不能・構造変化は検出可能なエラーとして外へ出す。
"""

from __future__ import annotations


class KindaiSyllabusError(Exception):
    """このMCPの基底例外。"""


class InvalidSyllabusNoError(KindaiSyllabusError):
    """シラバス番号の形式が不正(リクエスト前に弾く)。"""


class InvalidSearchConditionError(KindaiSyllabusError):
    """検索条件が空、または検索フォームに存在しない値が指定された。"""


class CourseNotFoundError(KindaiSyllabusError):
    """存在しないシラバス番号(公式は 302 → /customer/include/error.html)。"""


class SearchTooBroadError(KindaiSyllabusError):
    """公式検索の上限(4000件)を超えた。条件を絞る必要がある。"""


class SearchLayoutError(KindaiSyllabusError):
    """検索フォーム/結果ページの構造が想定と異なる(HTML構造変化を検出)。"""


class DetailLayoutError(KindaiSyllabusError):
    """詳細ページの構造が想定と異なる(HTML構造変化を検出)。"""


class UpstreamResponseError(KindaiSyllabusError):
    """通信または応答自体の問題(タイムアウト、想定外ステータス等)。"""


class FormStateRejectedError(UpstreamResponseError):
    """送ったフォーム状態(ViewState/EventValidation)を公式が受け付けなかった(302 → 共通エラー)。"""


class MaintenanceWindowError(KindaiSyllabusError):
    """メンテナンス時間帯(毎日 02:00〜07:00 JST)、またはメンテナンス表示の応答。送信しない/できない。"""
