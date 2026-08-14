"""Code Assistant 统一对话入口。

历史三个入口 chat_file.py / chat_mongodb.py / chat_redis.py 除 checkpointer 中间件
外逻辑基本重复，这里合并为一个 run_agent(backend=...)：通过参数选择
文件 / MongoDB / Redis 检查点中间件，其余行为（工具集、流式打印、线程管理）完全一致。

用法：
    python -m app.agent.entrypoints.chat --backend file
    python -m app.agent.entrypoints.chat --backend mongodb
    python -m app.agent.entrypoints.chat --backend redis
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import uuid
from contextlib import AsyncExitStack, contextmanager
from pathlib import Path
from typing import Any, Iterator, Sequence

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
)

from app.agent.graph import build_code_assistant_graph
from app.agent.runtime.stream_print import StreamPrinter
from app.agent.tools.brower_tools import browser_mcp_session
from app.agent.tools.docker_tools import docker_mcp_session
from app.agent.tools.file_tools import file_tools
from app.agent.tools.git_tools import git_mcp_session
from app.agent.tools.mongodb_tools import mongodb_mcp_session
from app.agent.tools.powershell_tools import powershell_mcp_session
from app.agent.tools.rag_tools import rag_tools


# ---------------------------------------------------------------------------
# 检查点中间件 1：文件（BaseCheckpointSaver 自定义实现）
# ---------------------------------------------------------------------------
class FileSaver(BaseCheckpointSaver[str]):
    """把 checkpoint 按 thread_id/checkpoint_id 序列化后存成 json 文件。"""

    def __init__(self, path: str) -> None:
        super().__init__()
        self.path = path
        os.makedirs(self.path, exist_ok=True)

    def _serialize_data(self, data) -> str:
        import pickle

        return base64.b64encode(pickle.dumps(data)).decode("utf-8")

    def _deserialize_data(self, data) -> Any:
        import pickle

        return pickle.loads(base64.b64decode(data))

    def _get_file_path(self, thread_id: str, checkpoint_id: str) -> str:
        dir_path = os.path.join(self.path, thread_id)
        os.makedirs(dir_path, exist_ok=True)
        return os.path.join(dir_path, checkpoint_id + ".json")

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        pass

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        thread_id = config["configurable"]["thread_id"]
        dir_path = os.path.join(self.path, thread_id)
        file_paths = list(Path(dir_path).glob("*.json"))
        if len(file_paths) != 0:
            file_paths.sort(key=lambda x: x.stem, reverse=True)
            checkpoint_id = file_paths[0].stem
            latest_checkpoint_file = os.path.join(dir_path, checkpoint_id + ".json")
            with open(latest_checkpoint_file, "r") as f:
                data = json.load(f)
            return CheckpointTuple(
                config={
                    "configurable": {
                        "thread_id": thread_id,
                        "checkpoint_id": checkpoint_id,
                    }
                },
                checkpoint=self._deserialize_data(data["checkpoint"]),
                metadata=self._deserialize_data(data["metadata"]),
            )
        return None

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        thread_id = config["configurable"]["thread_id"]
        file_path = self._get_file_path(thread_id, checkpoint["id"])
        data = {
            "checkpoint": self._serialize_data(checkpoint),
            "metadata": self._serialize_data(metadata),
        }
        with open(file_path, "w") as f:
            json.dump(data, f)

        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_id": checkpoint["id"],
            }
        }

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        pass

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return self.get_tuple(config)

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return self.put(config, checkpoint, metadata, new_versions)

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        pass


# ---------------------------------------------------------------------------
# 检查点中间件工厂：按 backend 选择 文件 / MongoDB / Redis
# ---------------------------------------------------------------------------
CHECKPOINT_FILE_DIR = r"D:\Jeluc\code_assistant\.tmp"


@contextmanager
def _file_checkpointer() -> Iterator[FileSaver]:
    yield FileSaver(CHECKPOINT_FILE_DIR)


@contextmanager
def _mongodb_checkpointer() -> Iterator[Any]:
    from langgraph.checkpoint.mongodb import MongoDBSaver

    with MongoDBSaver.from_conn_string(conn_string="mongodb://localhost:27017") as memory:
        yield memory


@contextmanager
def _redis_checkpointer() -> Iterator[Any]:
    from langgraph.checkpoint.redis import RedisSaver

    with RedisSaver.from_conn_string(redis_url="redis://localhost:6379") as memory:
        yield memory


CHECKPOINTERS: dict[str, Any] = {
    "file": _file_checkpointer,
    "mongodb": _mongodb_checkpointer,
    "redis": _redis_checkpointer,
}


# ---------------------------------------------------------------------------
# 统一对话入口
# ---------------------------------------------------------------------------
async def run_agent(backend: str = "mongodb") -> None:
    """启动交互式对话。

    backend: 检查点中间件选择，'file' | 'mongodb' | 'redis'，默认 'mongodb'。
    """
    checkpointer_factory = CHECKPOINTERS.get(backend)
    if checkpointer_factory is None:
        raise ValueError(f"未知 backend: {backend!r}，可选 {sorted(CHECKPOINTERS)}")

    # 整个对话期间保持 PowerShell / Browser / Docker / MongoDB / Git 的 stdio MCP session
    async with AsyncExitStack() as stack:
        powershell_tools = await stack.enter_async_context(powershell_mcp_session())
        browser_tools = await stack.enter_async_context(browser_mcp_session())
        docker_tools = await stack.enter_async_context(docker_mcp_session())
        mongodb_tools = await stack.enter_async_context(mongodb_mcp_session())
        git_tools = await stack.enter_async_context(git_mcp_session())
        memory = stack.enter_context(checkpointer_factory())

        agent = build_code_assistant_graph(
            tools=file_tools
            + powershell_tools
            + rag_tools
            + browser_tools
            + docker_tools
            + mongodb_tools
            + git_tools,
            checkpointer=memory,
        )

        # 每次启动使用新的 thread_id，避免复用旧图拓扑（planner/coder/reviewer）
        # 遗留的 checkpoint，导致 unknown node `tools` 或未完成 tool_calls 的 API 400。
        thread_id = f"ma-{uuid.uuid4().hex[:12]}"
        config = {"configurable": {"thread_id": thread_id}}
        print(f"thread_id: {thread_id}", flush=True)

        while True:
            message = input("请输入问题: ")
            if message == "exit":
                break
            if not message.strip():
                continue

            print("\n" + "=" * 50)
            print(f"用户: {message}")
            print("=" * 50, flush=True)

            printer = StreamPrinter()
            async for chunk in agent.astream(
                {"messages": [HumanMessage(content=message)]},
                config=config,
                stream_mode=["updates", "messages"],
                subgraphs=True,
            ):
                printer.consume(chunk)
            printer.close()

            print("\n[本轮结束]\n", flush=True)


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Code Assistant 对话入口")
    parser.add_argument(
        "--backend",
        choices=tuple(CHECKPOINTERS),
        default="mongodb",
        help="检查点中间件：file / mongodb / redis（默认 mongodb）",
    )
    args = parser.parse_args()
    asyncio.run(run_agent(args.backend))


if __name__ == "__main__":
    main()
