import asyncio
import json
from typing import Any

from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.mongodb import MongoDBSaver

from app.agent.model.deepseek import llm_deepseek
from app.agent.tools.file_tools import file_tools
from app.agent.tools.powershell_tools import powershell_mcp_session


def _format_content(content: Any) -> str:
    """把 message content 规范成可读字符串。"""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if item.get("type") == "text":
                    parts.append(str(item.get("text", "")))
                else:
                    parts.append(json.dumps(item, ensure_ascii=False, default=str))
            else:
                parts.append(str(item))
        return "\n".join(p for p in parts if p)
    return str(content)


def _print_section(title: str, body: str) -> None:
    body = (body or "").strip()
    if not body:
        return
    print(f"\n[{title}]")
    print(body)
    print("-" * 40, flush=True)


def _print_ai_message(msg: AIMessage, round_idx: int) -> None:
    """打印一轮模型输出：思考 → 工具调用 → 最终文本。"""
    reasoning = ""
    if isinstance(msg.additional_kwargs, dict):
        reasoning = msg.additional_kwargs.get("reasoning_content") or ""
    if not reasoning:
        reasoning = getattr(msg, "reasoning_content", None) or ""

    _print_section(f"思考 #{round_idx}", str(reasoning))

    if msg.tool_calls:
        lines = []
        for call in msg.tool_calls:
            name = call.get("name", "")
            args = call.get("args", {})
            call_id = call.get("id", "")
            try:
                args_text = json.dumps(args, ensure_ascii=False, indent=2)
            except TypeError:
                args_text = str(args)
            lines.append(f"- 工具: {name}\n  id: {call_id}\n  参数:\n{args_text}")
        _print_section(f"工具调用 #{round_idx}", "\n".join(lines))

    content = _format_content(msg.content)
    # 有 tool_calls 时 content 可能为空；无 tool_calls 时视为最终回复
    if content and not msg.tool_calls:
        _print_section("最终结果", content)
    elif content:
        _print_section(f"模型文本 #{round_idx}", content)


def _print_tool_message(msg: ToolMessage) -> None:
    name = getattr(msg, "name", "") or "unknown"
    call_id = getattr(msg, "tool_call_id", "") or ""
    body = _format_content(msg.content)
    header = f"工具结果 · {name}"
    if call_id:
        header += f" ({call_id})"
    _print_section(header, body or "(空结果)")


def _print_stream_update(chunk: dict, round_counter: list[int]) -> None:
    """解析 astream(updates) 的每个节点更新并打印。"""
    for node, update in chunk.items():
        if not isinstance(update, dict):
            continue
        messages = update.get("messages")
        if not messages:
            continue
        for msg in messages:
            if isinstance(msg, AIMessage):
                round_counter[0] += 1
                _print_ai_message(msg, round_counter[0])
            elif isinstance(msg, ToolMessage):
                _print_tool_message(msg)


async def run_agent():
    # 整个对话期间保持同一条 stdio MCP session，避免每次工具调用重启进程
    async with powershell_mcp_session() as powershell_tools:
        with MongoDBSaver.from_conn_string(
            conn_string="mongodb://localhost:27017"
        ) as memory:
            agent = create_agent(
                model=llm_deepseek,
                tools=file_tools + powershell_tools,
                checkpointer=memory,
            )

            config = {"configurable": {"thread_id": "12"}}
            while True:
                message = input("请输入问题: ")
                if message == "exit":
                    break
                if not message.strip():
                    continue

                print("\n" + "=" * 50)
                print(f"用户: {message}")
                print("=" * 50, flush=True)

                round_counter = [0]
                async for chunk in agent.astream(
                    {"messages": [HumanMessage(content=message)]},
                    config=config,
                    stream_mode="updates",
                ):
                    if isinstance(chunk, dict):
                        _print_stream_update(chunk, round_counter)

                print("\n[本轮结束]\n", flush=True)

            memory.close()


if __name__ == "__main__":
    asyncio.run(run_agent())
