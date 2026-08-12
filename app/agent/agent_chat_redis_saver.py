import asyncio

from langchain.agents import create_agent
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langgraph.checkpoint.redis import RedisSaver

from app.agent.model.deepseek import llm_deepseek
from app.agent.tools.file_tools import file_tools
from app.agent.tools.powershell_tools import powershell_mcp_session

memory = RedisSaver(redis_url="redis://localhost:6379")
memory.setup()

config = {"configurable": {"thread_id": "1"}}


def _extract_stream_text(chunk) -> str:
    """从 astream 的 chunk 中提取可打印文本。"""
    if isinstance(chunk, tuple) and len(chunk) == 2:
        _, payload = chunk
        if isinstance(payload, dict):
            messages = payload.get("messages")
            if isinstance(messages, list) and messages:
                last = messages[-1]
                if isinstance(last, (AIMessage, AIMessageChunk)):
                    content = last.content
                    return content if isinstance(content, str) else ""
            return ""
        if isinstance(payload, (AIMessage, AIMessageChunk)):
            content = payload.content
            return content if isinstance(content, str) else ""
        return ""

    if isinstance(chunk, dict):
        messages = chunk.get("messages")
        if isinstance(messages, list) and messages:
            last = messages[-1]
            if isinstance(last, (AIMessage, AIMessageChunk)):
                content = last.content
                return content if isinstance(content, str) else ""
        return ""

    if isinstance(chunk, (AIMessage, AIMessageChunk)):
        content = chunk.content
        return content if isinstance(content, str) else ""

    if isinstance(chunk, str):
        return chunk
    return ""


async def run_agent():
    async with powershell_mcp_session() as powershell_tools:
        agent = create_agent(
            model=llm_deepseek,
            tools=file_tools + powershell_tools,
            checkpointer=memory,
        )
        while True:
            message = input("请输入问题: ")
            if not message.strip():
                continue
            if message == "exit":
                break
            async for chunk in agent.astream(
                {"messages": [HumanMessage(content=message)]},
                config=config,
                stream_mode="messages",
            ):
                text = _extract_stream_text(chunk)
                if text:
                    print(text, end="", flush=True)
            print()


if __name__ == "__main__":
    asyncio.run(run_agent())
