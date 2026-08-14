"""LangChain tools for Milvus RAG (codebase + knowledge docs)."""

from typing import Literal

from langchain_core.tools import tool

from app.agent.rag.config import DEFAULT_TOP_K
from app.agent.rag.retriever import format_search_results


@tool
def rag_search(
    query: str,
    source: Literal["codebase", "docs", "both"] = "both",
    k: int = DEFAULT_TOP_K,
) -> str:
    """Search indexed project code and/or knowledge docs in Milvus.

    Use for: finding relevant source files, APIs, or documentation snippets
    before editing or answering questions about the repo / knowledge base.

    Args:
        query: Natural-language or keyword search query.
        source: `codebase` (repo code), `docs` (knowledge/), or `both`.
        k: Max number of chunks to return.
    """
    return format_search_results(query, source=source, k=k)


rag_tools = [rag_search]
