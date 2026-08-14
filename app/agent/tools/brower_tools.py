"""Baidu browser MCP 工具客户端（stdio）。

MCP 服务端 `brower_mcp_tools.py` 提供 `search_in_baidu`。
必须用 `browser_mcp_session()` 保持长生命周期 stdio session，
不要在模块顶层 `get_tools()` / 同步 `session()`：那会立刻关掉进程。

用法：
    async with browser_mcp_session() as browser_tools:
        agent = build_code_assistant_graph(
            tools=file_tools + browser_tools,
            checkpointer=memory,
        )
"""

import os
import sys
from contextlib import asynccontextmanager

from app.agent.utils.stdio_env import inherited_stdio_env
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools

_MCP_SCRIPT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "mcp", "brower_mcp_tools.py")
)

BROWSER_MCP_CONNECTION = {
    "transport": "stdio",
    "command": sys.executable,
    "args": [_MCP_SCRIPT],
    "env": inherited_stdio_env(),
}


@asynccontextmanager
async def browser_mcp_session():
    """保持一条 stdio MCP session，供整个 Agent 对话周期复用。"""
    client = MultiServerMCPClient({"brower_tools": BROWSER_MCP_CONNECTION})
    async with client.session("brower_tools") as session:
        tools = await load_mcp_tools(session)
        yield tools
