from __future__ import annotations

from typing import Literal

from langchain_core.documents import Document

from app.agent.rag.config import DEFAULT_TOP_K
from app.agent.rag.store import SourceType, similarity_search_with_score

SearchScope = Literal["codebase", "docs", "both"]


def _format_doc(doc: Document, score: float | None = None) -> str:
    meta = doc.metadata or {}
    source_type = meta.get("source_type", "?")
    path = meta.get("path", meta.get("abs_path", "?"))
    start_line = meta.get("start_line")
    loc = f"{path}:{start_line}" if start_line else path
    header = f"[{source_type}] {loc}"
    if score is not None:
        header += f" (score={score:.4f})"
    body = (doc.page_content or "").strip()
    return f"{header}\n{body}"


def search_rag(
    query: str,
    *,
    source: SearchScope = "both",
    k: int = DEFAULT_TOP_K,
) -> list[tuple[Document, float]]:
    """Similarity search across one or both Milvus collections."""
    if not query.strip():
        return []

    sources: list[SourceType]
    if source == "both":
        sources = ["codebase", "docs"]
    else:
        sources = [source]  # type: ignore[list-item]

    per_source_k = k if source != "both" else max(1, (k + 1) // 2)
    hits: list[tuple[Document, float]] = []

    for src in sources:
        try:
            pairs = similarity_search_with_score(src, query, k=per_source_k)
            for fields, score in pairs:
                text = str(fields.get("text") or "")
                meta = {
                    key: value
                    for key, value in fields.items()
                    if key != "text" and value is not None
                }
                if "source_type" not in meta:
                    meta["source_type"] = src
                hits.append((Document(page_content=text, metadata=meta), score))
        except Exception as exc:
            hits.append(
                (
                    Document(
                        page_content=f"(RAG {src} unavailable: {exc})",
                        metadata={"source_type": src, "path": "<error>"},
                    ),
                    -1.0,
                )
            )

    # COSINE via MilvusClient: higher distance usually means more similar
    hits.sort(key=lambda item: item[1], reverse=True)
    return hits[:k]


def format_search_results(
    query: str,
    *,
    source: SearchScope = "both",
    k: int = DEFAULT_TOP_K,
) -> str:
    hits = search_rag(query, source=source, k=k)
    if not hits:
        return f"No RAG hits for query={query!r} source={source}."
    blocks = [_format_doc(doc, score) for doc, score in hits]
    return (
        f"RAG results (query={query!r}, source={source}, k={k}):\n\n"
        + "\n\n---\n\n".join(blocks)
    )
