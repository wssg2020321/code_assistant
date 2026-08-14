# Code Assistant

多智能体协作架构的代码助手项目，主要为代码开发者服务。

## 简介

本项目基于多智能体协作架构，通过多个智能体分工协作，辅助开发者完成编码、调试、重构等日常开发工作，提升开发效率与代码质量。

## 目标用户

- 软件工程师 / 程序员
- 需要 AI 辅助进行代码开发与协作的团队

## 状态

项目初期搭建中。

当前流水线为骨架：`planner → coder → reviewer`。规划与审查节点为透传占位，**实际工具调用与编码执行落在 coder**（`create_agent` + 工具集）。

## 技术栈

- **LangGraph**：多智能体图编排（START → planner → coder → reviewer → END）
- **LLM**：DeepSeek（`ChatDeepSeek`，模型 `deepseek-v4-flash`，流式输出）
- **RAG**：Milvus 向量库 + OpenAI 嵌入（`text-embedding-3-small`）
- **工具接入**：LangChain 工具 + MCP（Model Context Protocol）stdio 会话

## 目录结构

```text
app/agent/
  state.py                 # 共享 AgentState（messages + scratchpad）
  graph.py                 # START→planner→coder→reviewer→END（compile 时注入 tools/checkpointer）
  roles/
    planner/               # 规划占位节点（仅写 scratchpad）
    coder/                 # create_agent + DeepSeek，承载全部工具调用
    reviewer/              # 审查占位节点（仅写 scratchpad）
  tools/                   # LangChain 工具客户端（含 rag_search / 5 组 MCP session）
  mcp/                     # MCP 服务端（PowerShell / Docker / Git / MongoDB / Browser）
  rag/                     # Milvus RAG（codebase + knowledge docs）
  model/                   # LLM 封装（DeepSeek）
  prompts/                 # 共享 prompt
  utils/                   # 通用工具（含 stdio_env：MCP 子进程环境）
  runtime/                 # 流式打印等运行时辅助
  entrypoints/             # chat / index_rag
knowledge/                 # 外部知识文档（索引到 ca_docs）
main.py                    # 统一启动入口（默认 MongoDB checkpointer）
```

## 工具集

coder 节点装配了以下工具（定义于 `app/agent/tools/`）：

| 工具组 | 来源 | 说明 |
| --- | --- | --- |
| `file_tools` | LangChain FileManagementToolkit | 文件读写管理 |
| `powershell_tools` | MCP stdio | PowerShell 窗口管理、脚本执行、结果读取 |
| `rag_tools` | LangChain `@tool` | `rag_search`：检索代码库 / 知识文档 |
| `browser_tools` | MCP stdio | 百度搜索 `search_in_baidu` |
| `docker_tools` | MCP stdio | Nginx 容器文件拷贝 / 权限设置 |
| `mongodb_tools` | MCP stdio | MongoDB CRUD / 查询 / 聚合 / 索引 |
| `git_tools` | MCP stdio | Git 状态 / 提交 / 分支 / 推送 / 拉取等 |

### MCP 服务端（app/agent/mcp/）

| 服务端 | 提供的工具 |
| --- | --- |
| `powershell_mcp_tools.py` | `list_powershell_windows` / `open_powershell` / `close_powershell` / `run_powershell_script` / `get_script_result` / `get_powershell_window_content` |
| `docker_mcp_tools.py` | `copy_file_to_nginx` / `copy_dir_to_nginx` / `chmod_nginx_web_files` |
| `git_mcp_tools.py` | `git_status` / `git_log` / `git_diff` / `git_show` / `git_add` / `git_commit` / `git_branch` / `git_checkout` / `git_pull` / `git_push` / `git_remote` / `git_stash` / `git_run` |
| `mongodb_mcp_tools.py` | `mongo_ping` / `mongo_list_databases` / `mongo_list_collections` / `mongo_find` / `mongo_find_one` / `mongo_count_documents` / `mongo_distinct` / `mongo_aggregate` / `mongo_insert_one` / `mongo_insert_many` / `mongo_update_one` / `mongo_update_many` / `mongo_replace_one` / `mongo_delete_one` / `mongo_delete_many` / `mongo_create_index` / `mongo_list_indexes` / `mongo_drop_index` / `mongo_drop_collection` / `mongo_drop_database` |
| `brower_mcp_tools.py` | `search_in_baidu` |

> 注意：MCP 工具必须通过各 `*_mcp_session()` 上下文管理器保持长生命周期 stdio session，窗口/连接/run 状态保存在 MCP 进程内存中；每次新建进程会丢失状态。`git_*` 工具的 HTTPS GitHub 认证依赖父进程环境中的 `GITHUB_TOKEN`（见 `app/agent/utils/stdio_env.py`）。

## RAG（Milvus）

本地 Milvus 默认 `http://localhost:19530`。集合：

- `ca_code`：仓库代码切块
- `ca_docs`：`knowledge/` 文档切块

嵌入默认 OpenAI `text-embedding-3-small`，维度 1536（需 `OPENAI_API_KEY`）。分块大小 / 重叠 / top-k 均可通过环境变量配置（见下）。

```bash
# 索引（建议先 --source docs 冒烟，再 all；--drop 重建集合）
python -m app.agent.entrypoints.index_rag --source docs --drop
python -m app.agent.entrypoints.index_rag --source codebase
python -m app.agent.entrypoints.index_rag --source all --drop

# Agent 侧通过工具 rag_search(query, source=codebase|docs|both)
python main.py
```

## 启动 / 调试

统一入口为仓库根目录的 `main.py`（默认 MongoDB checkpointer）：

```bash
# 需 PYTHONPATH 指向仓库根，或在 IDE 中直接调试 main.py
python main.py                 # MongoDB checkpointer
python main.py --backend redis # Redis checkpointer（redis://localhost:6379）
python main.py --backend file  # 文件 checkpointer（.tmp/）
```

检查点后端（`chat.py` 中的 `CHECKPOINTERS`）：
- `mongodb`：`MongoDBSaver`（`mongodb://localhost:27017`，默认）
- `redis`：`RedisSaver`（`redis://localhost:6379`）
- `file`：自定义 `FileSaver`，按 `thread_id/checkpoint_id` 存 JSON 到 `.tmp/`

每次启动使用新的 `thread_id`，避免复用旧图拓扑的遗留 checkpoint。整个对话期间通过 `AsyncExitStack` 保持所有 MCP stdio session 存活。

VS Code：选择调试配置 **Code Assistant**（或带 redis/file 的变体）。

## 环境变量

见 [`.env.example`](.env.example)，主要项：

- `DEEPSEEK_API_KEY`：LLM（DeepSeek）
- `OPENAI_API_KEY`：RAG 嵌入
- `EMBEDDING_MODEL` / `EMBEDDING_DIM`：嵌入模型与维度（默认 1536）
- `MILVUS_URI` / `MILVUS_TOKEN`：Milvus 连接
- `RAG_CODE_ROOT` / `RAG_DOCS_ROOT` / `RAG_COLLECTION_CODE` / `RAG_COLLECTION_DOCS` / `RAG_CHUNK_SIZE` / `RAG_CHUNK_OVERLAP` / `RAG_TOP_K`：RAG 根目录 / 集合 / 分块参数
- `MONGODB_URI`：MongoDB MCP 连接串
- `GITHUB_TOKEN`：Git MCP 的 HTTPS GitHub Bearer 认证
