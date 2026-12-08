"""調査で保存した実ページ(公開データ)からテスト用 fixture を作る。通信はしない。

    python scripts/make_fixtures.py <保存ディレクトリ> tests/fixtures

- メールアドレスらしき文字列は伏せる
- 検索結果の __VIEWSTATE(数百KB)は短い置き換え文字列にする(テストでは中身を使わない)
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

MAP = {
    "form.html": "search_form.html",
    "form_11N.html": "search_form_11N.html",
    "res_11N_prog_zenki_kouki.html": "search_results.html",
    "res_251.html": "search_no_hit.html",
    "res_empty.html": "search_too_many.html",
    "det_2611N00015.html": "detail_2611N00015.html",
    "det_2623200110.html": "detail_2623200110.html",
    "det_2641100077.html": "detail_2641100077.html",
    "det_2611900002.html": "detail_2611900002.html",
    "det_2611M00650.html": "detail_2611M00650.html",
    "det_2511N00015.html": "detail_2511N00015.html",
    "det_2411N00015.html": "detail_2411N00015.html",
}

EMAIL = re.compile(
    r"[A-Za-z0-9._%+-]+\s*(?:@|＠|\s+at\s+|\[at\]|\(at\)|＜at＞)\s*[A-Za-z0-9-]+(?:\s*\.\s*[A-Za-z0-9-]+)+",
    re.IGNORECASE,
)


def redact(text: str, big_state: bool) -> str:
    text = EMAIL.sub("(メールアドレスはfixtureでは伏せています)", text)
    if big_state:
        text = re.sub(r'(id="__VIEWSTATE" value=")[^"]*(")', r"\1__STATE__\2", text)
    return text


def main(src: str, dst: str) -> None:
    s, d = Path(src), Path(dst)
    for name, out in MAP.items():
        text = (s / name).read_text(encoding="utf-8")  # 改行はLFに揃う
        (d / out).write_text(redact(text, big_state=name.startswith("res_")), encoding="utf-8")
        print(name, "->", out)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
