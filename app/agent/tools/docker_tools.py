"""Nginx Docker MCP 工具客户端（stdio）。

MCP 服务端 `docker_mcp_tools.py`：
- copy_file_to_nginx / copy_dir_to_nginx / chmod_nginx_web_files
对当前 Docker 守护进程操作（本机或 DOCKER_HOST / context 云端）。

必须用 `docker_mcp_session()` 保持长生命周期 stdio session。
"""

import os
import sys
from contextlib import asynccontextmanager

from app.agent.utils.stdio_env import inherited_stdio_env
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools

_MCP_SCRIPT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "mcp", "docker_mcp_tools.py")
)

DOCKER_MCP_CONNECTION = {
    "transport": "stdio",
    "command": sys.executable,
    "args": [_MCP_SCRIPT],
    "env": inherited_stdio_env(),
}


@asynccontextmanager
async def docker_mcp_session():
    """保持一条 stdio MCP session，供整个 Agent 对话周期复用。"""
    client = MultiServerMCPClient({"docker_tools": DOCKER_MCP_CONNECTION})
    async with client.session("docker_tools") as session:
        tools = await load_mcp_tools(session)
        yield tools
