"""Git MCP 工具客户端（stdio）。

MCP 服务端 `git_mcp_tools.py` 提供：
- git_status / git_log / git_diff / git_show        查询
- git_add / git_commit / git_branch / git_checkout  变更
- git_pull / git_push / git_remote / git_stash      同步与暂存
- git_run                                          通用 git 子命令

必须用 `git_mcp_session()` 保持长生命周期 stdio session（与 PowerShell /
Docker / MongoDB 工具一致）。父进程环境需带上 GITHUB_TOKEN（inherited_stdio_env），
以便 git_pull / git_push 对 HTTPS GitHub 自动认证。

用法：
    async with git_mcp_session() as git_tools:
        agent = build_code_assistant_graph(
            tools=file_tools + git_tools + ...,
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
    os.path.join(os.path.dirname(__file__), "..", "mcp", "git_mcp_tools.py")
)

GIT_MCP_CONNECTION = {
    "transport": "stdio",
    "command": sys.executable,
    "args": [_MCP_SCRIPT],
    "env": inherited_stdio_env(),
}


@asynccontextmanager
async def git_mcp_session():
    """保持一条 stdio MCP session，供整个 Agent 对话周期复用。"""
    client = MultiServerMCPClient({"git_tools": GIT_MCP_CONNECTION})
    async with client.session("git_tools") as session:
        tools = await load_mcp_tools(session)
        yield tools
