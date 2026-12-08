"""コマンドライン(kindai-syllabus)。MCP と同じサービス層・キャッシュ・礼儀の決まりを使う。

    kindai-syllabus search --faculty 11N --course プログラミング --term 前期
    kindai-syllabus course 2611N00215
    kindai-syllabus options | departments 11N | faculties
    kindai-syllabus serve [--transport streamable-http --port 3000]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any, Sequence

from .errors import KindaiSyllabusError
from .service import SyllabusService


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="kindai-syllabus", description="近畿大学シラバス(読み取り専用)")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("search", help="検索")
    s.add_argument("--keyword", "-k", dest="query")
    s.add_argument("--course", dest="course_name")
    s.add_argument("--teacher")
    s.add_argument("--faculty")
    s.add_argument("--department", action="append")
    for opt in ("year-level", "credits", "term", "course-category", "requirement", "class-format",
                "language", "practical", "active-learning", "ict", "graduate-program"):
        s.add_argument(f"--{opt}", dest=opt.replace("-", "_"), action="append")
    s.add_argument("--sort", choices=["default", "department", "course", "teacher"])
    s.add_argument("--page", type=int, default=1)
    s.add_argument("--page-size", type=int, default=50)
    s.add_argument("--refresh", action="store_true")
    s.add_argument("--json", action="store_true", help="JSONで出力")

    c = sub.add_parser("course", help="詳細")
    c.add_argument("syllabus_no", nargs="+")
    c.add_argument("--refresh", action="store_true")
    c.add_argument("--json", action="store_true")

    sub.add_parser("faculties", help="学部コード一覧")
    sub.add_parser("options", help="検索条件の選択肢一覧")
    d = sub.add_parser("departments", help="学科一覧")
    d.add_argument("faculty")

    sv = sub.add_parser("serve", help="MCPサーバーを起動")
    sv.add_argument("rest", nargs=argparse.REMAINDER)
    return p


async def run(args: argparse.Namespace, service: SyllabusService) -> Any:
    if args.command == "search":
        kw = {k: getattr(args, k) for k in (
            "query", "course_name", "teacher", "faculty", "department", "year_level", "credits", "term",
            "course_category", "requirement", "class_format", "language", "practical", "active_learning",
            "ict", "graduate_program", "sort",
        )}
        return await service.search_courses(page=args.page, page_size=args.page_size, refresh=args.refresh, **kw)
    if args.command == "course":
        if len(args.syllabus_no) == 1:
            return (await service.get_course(args.syllabus_no[0], refresh=args.refresh)).model_dump(mode="json")
        res = await service.get_courses(args.syllabus_no, refresh=args.refresh)
        return [
            {"syllabus_no": r["syllabus_no"], "course": r["course"].model_dump(mode="json")} if "course" in r else r
            for r in res
        ]
    if args.command == "faculties":
        return await service.list_faculties()
    if args.command == "options":
        return await service.list_search_options()
    if args.command == "departments":
        return await service.list_departments(args.faculty)
    raise ValueError(args.command)


def _print_text(command: str, data: Any) -> None:
    if command == "search":
        print(f"全{data['total']}件 (page {data['page']}, {data['returned']}件表示){' [cache]' if data['cached'] else ''}")
        for i in data["items"]:
            print(f"{i['syllabus_no']}  {i['course_name']}  / {'，'.join(i['teachers'])}  "
                  f"[{i['year_level']} {i['credits_text']} {i['term']} {i['requirement']}]")
        print(f"出典: {data['source_url']}")
    elif command == "course" and isinstance(data, dict):
        for k in ("syllabus_no", "course_name", "teachers", "year_level", "credits_text", "term",
                  "course_category", "requirement", "class_format", "language", "evaluation", "textbooks", "url"):
            print(f"{k}: {data.get(k)}")
        for item in data.get("lesson_plan") or []:
            print(f"  {item['session']} {item['theme']}")
    else:
        print(json.dumps(data, ensure_ascii=False, indent=2))


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "serve":
        from .server import main as server_main

        server_main(args.rest)
        return 0

    async def _go() -> Any:
        svc = SyllabusService()
        try:
            return await run(args, svc)
        finally:
            await svc.aclose()

    try:
        data = asyncio.run(_go())
    except KindaiSyllabusError as exc:
        print(f"エラー({type(exc).__name__}): {exc}", file=sys.stderr)
        return 1
    if getattr(args, "json", False) or args.command in ("faculties", "options", "departments"):
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    else:
        _print_text(args.command, data)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
