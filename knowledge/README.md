# Knowledge base

Put project notes, design docs, and reference markdown here.

They are indexed into the Milvus collection `ca_docs` by:

```bash
python -m app.agent.entrypoints.index_rag --source docs
```

The agent can search them with the `rag_search` tool (`source=docs` or `both`).
