from functools import lru_cache

from langchain_openai import OpenAIEmbeddings

from app.agent.rag.config import EMBEDDING_MODEL


@lru_cache(maxsize=1)
def get_embeddings() -> OpenAIEmbeddings:
    """OpenAI embeddings（默认 text-embedding-3-small，dim=1536）。"""
    return OpenAIEmbeddings(model=EMBEDDING_MODEL)
