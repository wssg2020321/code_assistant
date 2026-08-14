"""PowerShell MCP 工具客户端（stdio）。

MCP 服务端 `powershell_mcp_tools.py` 提供窗口级工具：
- list_powershell_windows / open_powershell / close_powershell
- run_powershell_script（向窗口发脚本，返回 run_id）
- get_script_result（按 run_id 取输出）
- get_powershell_window_content（AttachConsole 读屏缓冲）

必须用 `powershell_mcp_session()` 保持长生命周期 stdio session：
窗口 HWND→pid 映射与未完成的 run 状态保存在 MCP 进程内存中；
`get_tools()` 每次新建进程会丢掉状态并可能闪退已打开窗口。

用法：
    async with powershell_mcp_session() as powershell_tools:
        agent = build_code_assistant_graph(
            tools=file_tools + powershell_tools,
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
    os.path.join(os.path.dirname(__file__), "..", "mcp", "powershell_mcp_tools.py")
)

POWERSHELL_MCP_CONNECTION = {
    "transport": "stdio",
    "command": sys.executable,
    "args": [_MCP_SCRIPT],
    "env": inherited_stdio_env(),
}


@asynccontextmanager
async def powershell_mcp_session():
    """保持一条 stdio MCP session，供整个 Agent 对话周期复用。"""
    client = MultiServerMCPClient({"powershell_tools": POWERSHELL_MCP_CONNECTION})
    async with client.session("powershell_tools") as session:
        tools = await load_mcp_tools(session)
        yield tools
