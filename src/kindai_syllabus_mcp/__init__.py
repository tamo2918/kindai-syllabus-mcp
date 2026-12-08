"""近畿大学 公式公開シラバスの読み取り専用 MCP サーバー / CLI。"""

__version__ = "0.2.0"


def main() -> None:
    """entry point: kindai-syllabus-mcp (MCPサーバー。既定 stdio)。"""
    from .server import main as server_main

    server_main()


def run_cli() -> None:
    """entry point: kindai-syllabus (コマンドライン)。"""
    from .cli import main as cli_main

    raise SystemExit(cli_main())
