# Code Assistant architecture

The runtime graph is `planner → coder → reviewer`.

- **planner**: stub for now; writes scratchpad only.
- **coder**: tool-using agent (`create_agent`) with file tools, PowerShell MCP, and RAG search.
- **reviewer**: stub for now.

RAG uses local Milvus:

- Collection `ca_code`: repository source chunks
- Collection `ca_docs`: files under `knowledge/`

Default embeddings: OpenAI `text-embedding-3-small` (dim 1536).
Milvus URI default: `http://localhost:19530`.
