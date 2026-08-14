from __future__ import annotations

from typing import Any, Literal, Optional

from pymilvus import DataType, MilvusClient

from app.agent.rag.config import (
    COLLECTION_CODE,
    COLLECTION_DOCS,
    EMBEDDING_DIM,
    milvus_connection_args,
)
from app.agent.rag.embeddings import get_embeddings

SourceType = Literal["codebase", "docs"]

_TEXT_MAX = 65535
_PATH_MAX = 1024


def collection_name_for(source: SourceType) -> str:
    if source == "codebase":
        return COLLECTION_CODE
    if source == "docs":
        return COLLECTION_DOCS
    raise ValueError(f"unknown source: {source}")


def get_client() -> MilvusClient:
    return MilvusClient(**milvus_connection_args())


def ensure_collection(client: MilvusClient, name: str, *, drop_old: bool = False) -> None:
    if drop_old and client.has_collection(name):
        client.drop_collection(name)
    if client.has_collection(name):
        return

    schema = MilvusClient.create_schema(auto_id=True, enable_dynamic_field=True)
    schema.add_field(
        field_name="id", datatype=DataType.INT64, is_primary=True, auto_id=True
    )
    schema.add_field(
        field_name="text", datatype=DataType.VARCHAR, max_length=_TEXT_MAX
    )
    schema.add_field(
        field_name="vector", datatype=DataType.FLOAT_VECTOR, dim=EMBEDDING_DIM
    )
    schema.add_field(
        field_name="source_type", datatype=DataType.VARCHAR, max_length=32
    )
    schema.add_field(
        field_name="path", datatype=DataType.VARCHAR, max_length=_PATH_MAX
    )

    index_params = client.prepare_index_params()
    index_params.add_index(
        field_name="vector",
        index_type="AUTOINDEX",
        metric_type="COSINE",
    )
    client.create_collection(
        collection_name=name,
        schema=schema,
        index_params=index_params,
    )


def _clip(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    return text[: max_len - 3] + "..."


def add_texts(
    source: SourceType,
    texts: list[str],
    metadatas: Optional[list[dict[str, Any]]] = None,
    *,
    drop_old: bool = False,
) -> list[int]:
    """Embed and insert texts into the Milvus collection for `source`."""
    if not texts:
        return []

    client = get_client()
    name = collection_name_for(source)
    ensure_collection(client, name, drop_old=drop_old)

    embeddings = get_embeddings()
    vectors = embeddings.embed_documents(texts)
    metadatas = metadatas or [{} for _ in texts]

    rows: list[dict[str, Any]] = []
    for text, vector, meta in zip(texts, vectors, metadatas):
        row: dict[str, Any] = {
            "text": _clip(text, _TEXT_MAX),
            "vector": vector,
            "source_type": str(meta.get("source_type", source)),
            "path": _clip(str(meta.get("path", "")), _PATH_MAX),
        }
        # dynamic fields
        for key, value in meta.items():
            if key in ("source_type", "path", "text", "vector", "id"):
                continue
            if isinstance(value, (str, int, float, bool)) or value is None:
                row[key] = value
            else:
                row[key] = str(value)
        rows.append(row)

    result = client.insert(collection_name=name, data=rows)
    # flush so search sees data immediately in local setups
    client.flush(name)
    ids = result.get("ids") if isinstance(result, dict) else None
    return list(ids) if ids else []


def similarity_search_with_score(
    source: SourceType,
    query: str,
    *,
    k: int = 5,
) -> list[tuple[dict[str, Any], float]]:
    """Return (hit_fields, distance) pairs. Lower distance is closer for some metrics;
    for COSINE via MilvusClient, `distance` is often similarity score — we keep raw value.
    """
    client = get_client()
    name = collection_name_for(source)
    if not client.has_collection(name):
        raise RuntimeError(
            f"Milvus collection {name!r} not found. "
            f"Run: python -m app.agent.entrypoints.index_rag --source {source}"
        )

    vector = get_embeddings().embed_query(query)
    raw = client.search(
        collection_name=name,
        data=[vector],
        limit=k,
        output_fields=["text", "source_type", "path", "abs_path", "ext", "start_line"],
        search_params={"metric_type": "COSINE"},
    )
    hits = raw[0] if raw else []
    out: list[tuple[dict[str, Any], float]] = []
    for hit in hits:
        # pymilvus may return dict-like Hit
        if isinstance(hit, dict):
            entity = hit.get("entity") or hit
            distance = float(hit.get("distance", hit.get("score", 0.0)))
            fields = dict(entity) if not isinstance(entity, dict) else entity
        else:
            distance = float(getattr(hit, "distance", 0.0))
            fields = {
                "text": hit.get("text") if hasattr(hit, "get") else hit["text"],
                "source_type": hit.get("source_type"),
                "path": hit.get("path"),
            }
            for key in ("abs_path", "ext", "start_line"):
                try:
                    fields[key] = hit.get(key)
                except Exception:
                    pass
        out.append((fields, distance))
    return out
