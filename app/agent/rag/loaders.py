from __future__ import annotations

from pathlib import Path
from typing import Iterable

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.agent.rag.config import (
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    CODE_EXTENSIONS,
    CODE_ROOT,
    DOCS_EXTENSIONS,
    DOCS_ROOT,
    IGNORE_DIR_NAMES,
)


def _should_skip_dir(name: str) -> bool:
    return name in IGNORE_DIR_NAMES or name.startswith(".")


def iter_files(root: Path, extensions: set[str]) -> Iterable[Path]:
    if not root.exists():
        return
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(_should_skip_dir(part) for part in path.parts):
            continue
        if path.suffix.lower() in extensions:
            yield path


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        try:
            return path.read_text(encoding="gbk")
        except OSError:
            return None
    except OSError:
        return None


def _splitter() -> RecursiveCharacterTextSplitter:
    return RecursiveCharacterTextSplitter(
        chunk_size=CHUNK_SIZE,
        chunk_overlap=CHUNK_OVERLAP,
        add_start_index=True,
    )


def load_codebase_documents(root: Path | None = None) -> list[Document]:
    """Load and chunk source files under the code root."""
    base = (root or CODE_ROOT).resolve()
    splitter = _splitter()
    docs: list[Document] = []

    for path in iter_files(base, CODE_EXTENSIONS):
        text = _read_text(path)
        if not text or not text.strip():
            continue
        rel = str(path.relative_to(base)).replace("\\", "/")
        base_doc = Document(
            page_content=text,
            metadata={
                "source_type": "codebase",
                "path": rel,
                "abs_path": str(path),
                "ext": path.suffix.lower(),
            },
        )
        for chunk in splitter.split_documents([base_doc]):
            start = chunk.metadata.get("start_index")
            if start is not None:
                # approximate 1-based line for display
                chunk.metadata["start_line"] = text.count("\n", 0, int(start)) + 1
            docs.append(chunk)
    return docs


def load_docs_documents(root: Path | None = None) -> list[Document]:
    """Load and chunk knowledge docs (md/txt/rst)."""
    base = (root or DOCS_ROOT).resolve()
    splitter = _splitter()
    docs: list[Document] = []

    for path in iter_files(base, DOCS_EXTENSIONS):
        text = _read_text(path)
        if not text or not text.strip():
            continue
        rel = str(path.relative_to(base)).replace("\\", "/")
        base_doc = Document(
            page_content=text,
            metadata={
                "source_type": "docs",
                "path": rel,
                "abs_path": str(path),
                "ext": path.suffix.lower(),
            },
        )
        docs.extend(splitter.split_documents([base_doc]))
    return docs
