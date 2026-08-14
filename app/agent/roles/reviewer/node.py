from app.agent.state import AgentState


async def reviewer_node(state: AgentState) -> dict:
    """Stub reviewer: update scratchpad only — do not inject AIMessages into the LLM thread."""
    return {"scratchpad": "[reviewer] stub — no review generated"}
