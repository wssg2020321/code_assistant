from typing import Any, Optional, Sequence

from langgraph.graph import END, START, StateGraph

from app.agent.roles.coder import build_coder_agent
from app.agent.roles.planner import planner_node
from app.agent.roles.reviewer import reviewer_node
from app.agent.state import AgentState


def build_code_assistant_graph(
    tools: Sequence[Any],
    checkpointer: Optional[Any] = None,
):
    """Compile planner → coder → reviewer. Tools/checkpointer injected by entrypoints."""
    coder = build_coder_agent(tools)

    builder = StateGraph(AgentState)
    builder.add_node("planner", planner_node)
    builder.add_node("coder", coder)
    builder.add_node("reviewer", reviewer_node)
    builder.add_edge(START, "planner")
    builder.add_edge("planner", "coder")
    builder.add_edge("coder", "reviewer")
    builder.add_edge("reviewer", END)

    return builder.compile(checkpointer=checkpointer)
