import asyncio
import base64
import json
import os
from pathlib import Path
from typing import Sequence, Any, Iterator, AsyncIterator

from langchain.agents import create_agent
from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    Checkpoint,
    CheckpointMetadata,
    ChannelVersions,
    CheckpointTuple,
)

from app.agent.model.deepseek import llm_deepseek
from app.agent.tools.file_tools import file_tools
from app.agent.tools.powershell_tools import powershell_mcp_session

thread_id = 1

config = {"configurable": {"thread_id": thread_id}}


class FileSaver(BaseCheckpointSaver[str]):
    def __init__(self, path) -> None:
        super().__init__()
        self.path = path
        os.makedirs(self.path, exist_ok=True)

    def __serialize_data(self, data) -> str:
        import pickle

        pickle_str = pickle.dumps(data)
        return base64.b64encode(pickle_str).decode("utf-8")

    def __deserialize_data(self, data) -> Any:
        import pickle

        return pickle.loads(base64.b64decode(data))

    def __get_file_path(self, thread_id: str, checkpoint_id: str) -> str:
        dir_path = os.path.join(self.path, thread_id)
        os.makedirs(dir_path, exist_ok=True)
        file_path = os.path.join(dir_path, checkpoint_id + ".json")
        return file_path

    def list(
            self,
            config: RunnableConfig | None,
            *,
            filter: dict[str, Any] | None = None,
            before: RunnableConfig | None = None,
            limit: int | None = None
    ) -> Iterator[CheckpointTuple]:
        pass

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        thread_id = config["configurable"]["thread_id"]
        dir_path = os.path.join(self.path, thread_id)
        file_paths = list(Path(dir_path).glob("*.json"))
        if len(file_paths) != 0:
            file_paths.sort(key=lambda x: x.stem, reverse=True)
            file_path = file_paths[0]
            checkpoint_id = file_path.stem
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
                checkpoint=self.__deserialize_data(data["checkpoint"]),
                metadata=self.__deserialize_data(data["metadata"]),
            )

    def put(
            self,
            config: RunnableConfig,
            checkpoint: Checkpoint,
            metadata: CheckpointMetadata,
            new_versions: ChannelVersions,
    ) -> RunnableConfig:
        thread_id = config["configurable"]["thread_id"]
        file_path = self.__get_file_path(thread_id, checkpoint["id"])
        data = {
            "checkpoint": self.__serialize_data(checkpoint),
            "metadata": self.__serialize_data(metadata),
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

    async def aput(self, config: RunnableConfig, checkpoint: Checkpoint, metadata: CheckpointMetadata,
                   new_versions: ChannelVersions) -> RunnableConfig:
        return self.put(config, checkpoint, metadata, new_versions)

    async def aput_writes(self, config: RunnableConfig, writes: Sequence[tuple[str, Any]], task_id: str,
                          task_path: str = "") -> None:
        pass


async def run_agent():
    path = r"D:\Jeluc\code_assistant\.tmp"
    memory = FileSaver(path)

    async with powershell_mcp_session() as powershell_tools:
        agent = create_agent(
            model=llm_deepseek,
            tools=file_tools + powershell_tools,
            checkpointer=memory,
        )

        config = {"configurable": {"thread_id": "5"}}
        while True:
            message = input("请输入问题: ")
            if message == "exit":
                break
            async for chunk in agent.astream(
                {"messages": [HumanMessage(content=message)]}, config=config
            ):
                for key, value in chunk.items():
                    print(f"{key}: {value}", end="", flush=True)
            print()


if __name__ == "__main__":
    asyncio.run(run_agent())
