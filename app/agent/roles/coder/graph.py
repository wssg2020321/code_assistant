from typing import Any, Sequence

from langchain.agents import create_agent

from app.agent.model.deepseek import llm_deepseek


def build_coder_agent(tools: Sequence[Any]):
    """Build the coder subgraph (tool-using agent). Checkpointer lives on the parent graph."""
    return create_agent(
        model=llm_deepseek,
        tools=list(tools),
    )
