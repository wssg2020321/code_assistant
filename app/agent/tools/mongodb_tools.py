"""MongoDB MCP 工具客户端（stdio）。

MCP 服务端 `mongodb_mcp_tools.py` 提供数据库/集合/文档 CRUD、查询、聚合与索引操作：
- mongo_ping / mongo_list_databases / mongo_list_collections
- mongo_find / mongo_find_one / mongo_count_documents / mongo_distinct / mongo_aggregate
- mongo_insert_one / mongo_insert_many / mongo_update_one / mongo_update_many
- mongo_replace_one / mongo_delete_one / mongo_delete_many
- mongo_create_index / mongo_list_indexes / mongo_drop_index
- mongo_drop_collection / mongo_drop_database（需 confirm）

必须用 `mongodb_mcp_session()` 保持长生命周期 stdio session：
连接配置与 pymongo 客户端缓存在 MCP 进程内存中；
`get_tools()` 每次新建进程会丢掉状态并可能闪退。

用法：
    async with mongodb_mcp_session() as mongodb_tools:
        agent = build_code_assistant_graph(
            tools=file_tools + powershell_tools + mongodb_tools,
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
    os.path.join(os.path.dirname(__file__), "..", "mcp", "mongodb_mcp_tools.py")
)

MONGODB_MCP_CONNECTION = {
    "transport": "stdio",
    "command": sys.executable,
    "args": [_MCP_SCRIPT],
    "env": inherited_stdio_env(),
}


@asynccontextmanager
async def mongodb_mcp_session():
    """保持一条 stdio MCP session，供整个 Agent 对话周期复用。"""
    client = MultiServerMCPClient({"mongodb_tools": MONGODB_MCP_CONNECTION})
    async with client.session("mongodb_tools") as session:
        tools = await load_mcp_tools(session)
        yield tools
