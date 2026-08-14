from app.agent.state import AgentState


async def planner_node(state: AgentState) -> dict:
    """Stub planner: update scratchpad only — do not inject AIMessages into the LLM thread."""
    return {"scratchpad": "[planner] stub — no plan generated"}
