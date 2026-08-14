"""Index codebase / knowledge docs into local Milvus.

Examples:
    python -m app.agent.entrypoints.index_rag --source codebase
    python -m app.agent.entrypoints.index_rag --source docs --drop
    python -m app.agent.entrypoints.index_rag --source all
"""

from __future__ import annotations

import argparse
from pathlib import Path

from app.agent.rag.config import CODE_ROOT, DOCS_ROOT, MILVUS_URI
from app.agent.rag.indexer import index_codebase, index_docs


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Index RAG corpora into Milvus")
    parser.add_argument(
        "--source",
        choices=("codebase", "docs", "all"),
        default="all",
        help="What to index (default: all)",
    )
    parser.add_argument(
        "--drop",
        action="store_true",
        help="Drop and recreate the target collection before indexing",
    )
    parser.add_argument(
        "--code-root",
        type=Path,
        default=None,
        help=f"Code root (default: {CODE_ROOT})",
    )
    parser.add_argument(
        "--docs-root",
        type=Path,
        default=None,
        help=f"Docs root (default: {DOCS_ROOT})",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    print(f"Milvus: {MILVUS_URI}", flush=True)

    if args.source in ("codebase", "all"):
        root = args.code_root or CODE_ROOT
        n = index_codebase(root, drop_old=args.drop)
        print(f"codebase indexed: {n} chunks from {root}", flush=True)

    if args.source in ("docs", "all"):
        root = args.docs_root or DOCS_ROOT
        n = index_docs(root, drop_old=args.drop)
        print(f"docs indexed: {n} chunks from {root}", flush=True)


if __name__ == "__main__":
    main()
