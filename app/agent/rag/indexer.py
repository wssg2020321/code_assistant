from __future__ import annotations

from pathlib import Path
from typing import Optional

from app.agent.rag.loaders import load_codebase_documents, load_docs_documents
from app.agent.rag.store import add_texts


def _index_documents(source: str, documents, *, drop_old: bool) -> int:
    if not documents:
        return 0
    texts = [d.page_content for d in documents]
    metadatas = [dict(d.metadata or {}) for d in documents]
    add_texts(source, texts, metadatas, drop_old=drop_old)  # type: ignore[arg-type]
    return len(documents)


def index_codebase(
    root: Optional[Path] = None,
    *,
    drop_old: bool = False,
) -> int:
    """Index codebase into Milvus collection `ca_code`. Returns chunk count."""
    return _index_documents("codebase", load_codebase_documents(root), drop_old=drop_old)


def index_docs(
    root: Optional[Path] = None,
    *,
    drop_old: bool = False,
) -> int:
    """Index knowledge docs into Milvus collection `ca_docs`. Returns chunk count."""
    return _index_documents("docs", load_docs_documents(root), drop_old=drop_old)
