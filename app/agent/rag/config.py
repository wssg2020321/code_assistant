from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

REPO_ROOT = Path(__file__).resolve().parents[3]

MILVUS_URI = os.getenv("MILVUS_URI", "http://localhost:19530")
MILVUS_TOKEN = os.getenv("MILVUS_TOKEN", "")

EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "text-embedding-3-small")
# text-embedding-3-small / ada-002 → 1536（与现有 docs collection 一致）
EMBEDDING_DIM = int(os.getenv("EMBEDDING_DIM", "1536"))

COLLECTION_CODE = os.getenv("RAG_COLLECTION_CODE", "ca_code")
COLLECTION_DOCS = os.getenv("RAG_COLLECTION_DOCS", "ca_docs")

CODE_ROOT = Path(os.getenv("RAG_CODE_ROOT", str(REPO_ROOT))).resolve()
DOCS_ROOT = Path(os.getenv("RAG_DOCS_ROOT", str(REPO_ROOT / "knowledge"))).resolve()

CHUNK_SIZE = int(os.getenv("RAG_CHUNK_SIZE", "1000"))
CHUNK_OVERLAP = int(os.getenv("RAG_CHUNK_OVERLAP", "150"))
DEFAULT_TOP_K = int(os.getenv("RAG_TOP_K", "5"))

CODE_EXTENSIONS = {
    ".py",
    ".pyi",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".json",
    ".toml",
    ".yaml",
    ".yml",
    ".md",
    ".txt",
    ".ps1",
    ".sql",
    ".css",
    ".html",
    ".java",
    ".go",
    ".rs",
    ".c",
    ".cpp",
    ".h",
    ".hpp",
}

DOCS_EXTENSIONS = {".md", ".txt", ".rst", ".markdown"}

IGNORE_DIR_NAMES = {
    ".git",
    ".idea",
    ".vscode",
    ".cursor",
    ".tmp",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    ".mypy_cache",
    ".pytest_cache",
    "dist",
    "build",
    ".eggs",
}


def milvus_connection_args() -> dict:
    args: dict = {"uri": MILVUS_URI}
    if MILVUS_TOKEN:
        args["token"] = MILVUS_TOKEN
    return args
