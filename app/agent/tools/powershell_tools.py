"""PowerShell MCP 工具客户端（stdio）。

`run_powershell_script` 已改为 MCP 进程内 subprocess 执行并直接返回输出，
不再依赖交互窗口，因此单次 `get_tools()` 也能跑通「执行命令」。

仍建议用 `powershell_mcp_session()` 保持一条长生命周期 session：
- `open_powershell` / `close_powershell` 依赖进程内 `_managed_pids`
- 避免每次工具调用都重启 MCP 子进程（更慢，且会关掉已打开的窗口）

用法：
    async with powershell_mcp_session() as powershell_tools:
        agent = create_agent(..., tools=file_tools + powershell_tools, ...)
"""
import os
import sys
from contextlib import asynccontextmanager

from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools

_MCP_SCRIPT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "mcp", "powershell_mcp_tools.py")
)

POWERSHELL_MCP_CONNECTION = {
    "transport": "stdio",
    "command": sys.executable,
    "args": [_MCP_SCRIPT],
}


@asynccontextmanager
async def powershell_mcp_session():
    """保持一条 stdio MCP session，供整个 Agent 对话周期复用。"""
    client = MultiServerMCPClient({"powershell_tools": POWERSHELL_MCP_CONNECTION})
    async with client.session("powershell_tools") as session:
        tools = await load_mcp_tools(session)
        yield tools
