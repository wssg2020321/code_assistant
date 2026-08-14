# Code Assistant

多智能体协作架构的代码助手项目，主要为代码开发者服务。

## 简介

本项目基于多智能体协作架构，通过多个智能体分工协作，辅助开发者完成编码、调试、重构等日常开发工作，提升开发效率与代码质量。

## 目标用户

- 软件工程师 / 程序员
- 需要 AI 辅助进行代码开发与协作的团队

## 状态

项目初期搭建中。

当前流水线为骨架：`planner → coder → reviewer`。规划与审查节点为透传占位，**实际工具调用与编码执行落在 coder**。

## 目录结构

```text
app/agent/
  state.py                 # 共享 AgentState
  graph.py                 # START→planner→coder→reviewer→END
  roles/
    planner/               # 规划占位节点
    coder/                 # create_agent + file / PowerShell 工具
    reviewer/              # 审查占位节点
  tools/                   # LangChain 工具客户端（含 rag_search）
  rag/                     # Milvus RAG（codebase + knowledge docs）
  mcp/                     # MCP 服务端（PowerShell 等）
  model/                   # LLM 封装
  prompts/                 # 共享 prompt
  utils/                   # 通用工具
  runtime/                 # 流式打印等运行时辅助
  entrypoints/             # chat_* / index_rag
knowledge/                 # 外部知识文档（索引到 ca_docs）
```

## RAG（Milvus）

本地 Milvus 默认 `http://localhost:19530`。集合：

- `ca_code`：仓库代码切块
- `ca_docs`：`knowledge/` 文档切块

嵌入默认 OpenAI `text-embedding-3-small`（需 `OPENAI_API_KEY`）。

```bash
# 索引（建议先 --source docs 冒烟，再 all）
python -m app.agent.entrypoints.index_rag --source docs --drop
python -m app.agent.entrypoints.index_rag --source codebase
python -m app.agent.entrypoints.index_rag --source all --drop

# Agent 侧通过工具 rag_search(query, source=codebase|docs|both)
python main.py
```

环境变量见 [`.env.example`](.env.example)。

## 启动 / 调试

统一入口为仓库根目录的 `main.py`（默认 MongoDB checkpointer）：

```bash
# 需 PYTHONPATH 指向仓库根，或在 IDE 中直接调试 main.py
python main.py
python main.py --backend redis
python main.py --backend file
```

VS Code：选择调试配置 **Code Assistant**（或带 redis/file 的变体）。
