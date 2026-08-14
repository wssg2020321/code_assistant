"""MCP stdio 子进程环境。

langchain-mcp / MCP SDK 默认只继承 PATH、HOME 等少量变量。
Selenium Manager、Chrome、证书、代理都依赖完整环境，因此客户端应显式传入。
"""

from __future__ import annotations

import os


def inherited_stdio_env() -> dict[str, str]:
    """复制当前进程环境，供 MCP stdio `env=` 使用（跨平台）。"""
    return {
        key: value
        for key, value in os.environ.items()
        if isinstance(value, str) and not value.startswith("()")
    }
