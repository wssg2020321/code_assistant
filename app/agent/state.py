from typing import Annotated, Optional

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field


class AgentState(BaseModel):
    """Top-level multi-agent state shared by planner → coder → reviewer."""

    messages: Annotated[list[AnyMessage], add_messages] = Field(default_factory=list)
    scratchpad: Optional[str] = Field(
        default=None,
        description="Scratch notes for planning / review (not shown to tools).",
    )
