# 04 · 核心领域

## 1. 工作流引擎

### 架构分工

工作流的“图执行”通用能力已抽取到外部库 `graphon`（langgenius fork，锁定在 `api/pyproject.toml` 的 git rev），Dify 侧保留业务节点与编排：

| 层 | 位置 | 职责 |
| --- | --- | --- |
| 执行引擎 | `graphon`（`Engine`、`Graph`、`CommandChannel`、`Layer`、事件过滤） | 节点调度、循环/迭代容器、执行限制、事件流 |
| 模型运行时 | `graphon.model_runtime` | LLM/Embedding/Rerank/TTS/STT/Moderation 基类与实体 |
| 工作流入口 | `api/core/workflow/workflow_entry.py` | `WorkflowEntry`：图初始化、运行、单节点/自由节点执行、变量池映射 |
| 节点 | `api/core/workflow/nodes/` | 节点类型实现 |
| 节点工厂 | `api/core/workflow/node_factory.py` | 节点类解析与图构建 |
| 系统变量/变量池 | `api/core/workflow/system_variables.py`、`variable_pool_initializer.py` | 预置系统变量与变量池初始化 |

### 节点类型

`api/core/workflow/nodes/` 下的节点族：

| 节点 | 说明 |
| --- | --- |
| `agent` / `agent_v2` | Agent 节点（v1 与 v2 运行时） |
| `datasource` | 数据源节点 |
| `human_input` / `human_input_v2` | 人机交互（暂停等待输入） |
| `knowledge_index` / `knowledge_retrieval` | 知识库写入与检索 |
| `trigger_plugin` / `trigger_schedule` / `trigger_webhook` | 触发节点 |

`graphon.nodes.BuiltinNodeTypes` 提供内建节点类型，Dify 通过 `resolve_workflow_node_class` 与 `DifyNodeFactory` 映射到具体实现。

### 执行模型

- `WorkflowEntry.run()` 产出 `Generator[EngineEvent]`，事件流经 `ResponseStreamFilter` 与 `filter_engine_events` 过滤后推送客户端。
- 容器节点（循环/迭代）由 `graphon.engine.container_handler` 处理；`WorkflowToolContainerHandler` 支持“工作流即工具”的嵌套执行。
- `WorkflowRunDriver` 驱动单节点调试运行。

`WorkflowEntry.run()` 的主要生产调用者是 `api/core/workflow/generator/runner.py:_run_stage`。它把入口生成器接到生成任务阶段，异常时转成 `GraphRunFailedEvent`。在入口内部，Dify 构造 `graphon.Engine`，加入执行上下文、执行限制和可选可观测性 layer，再由 `iter_dify_graph_engine_events` 把 graphon 事件转成 Dify 对外事件。节点实现通过 `DifyNodeFactory` 和 `resolve_workflow_node_class` 解析，具体模型调用继续下沉到 `ModelManager`。

## 2. RAG 流水线

`api/core/rag/` 覆盖从文档到检索的完整链路：

```text
extractor ─► splitter ─► embedding ─► index_processor ─► (向量库/关键词索引)
                                                          │
                                   query ─► retrieval ─► rerank ─► 上下文
```

| 模块 | 职责 |
| --- | --- |
| `extractor/` | 文档文本提取（PDF/PPT/Word…） |
| `splitter/` | 分段策略 |
| `embedding/` | 向量化（调用 `ModelManager` 的 embedding 模型） |
| `index_processor/` | 索引处理器（`IndexProcessorFactory` 选择向量库/关键词索引实现） |
| `retrieval/` | 检索 |
| `rerank/` | 重排序 |
| `datasource/` | 数据源连接（Notion、网站等） |
| `docstore/`、`cleaner/`、`pipeline/` | 文档存储、清洗、流水线编排 |
| `summary_index/` | 摘要索引 |

异步侧由 `api/tasks/`（`document_indexing_task`、`add_document_to_index_task`、`batch_*`、`recover_document_indexing_task` 等）配合 Celery 完成。

`DatasetRetrieval.knowledge_retrieval()` 面向知识检索节点、工具和内部服务，先执行租户限流和可用数据集筛选，再处理 metadata filtering。`DatasetRetrieval.retrieve()` 面向 Chat 和 Completion runner，按配置选择 single 或 multiple retrieve，并在需要时调用 `ModelManager` 取得规划或查询改写模型。两条路径都会处理 Dify 文档与 external 文档分流、segment 授权、命中回调、内容签名和文件预览 URL。

`retrieve()` 的直接生产调用者包括 `api/core/app/apps/chat/app_runner.py` 和 `api/core/app/apps/completion/app_runner.py`。这使 RAG 上下文在 prompt 组装前完成，模型 runner 只消费已经整理好的 context 与 `context_files`。

## 3. 模型运行时与插件化

本版本模型供应商已插件化：

- `api/core/model_manager.py` 的 `ModelManager` 是统一入口：调用 `graphon.model_runtime` 的 LLM/Embedding/Rerank/TTS/STT/Moderation，负责 provider 解析、模型负载均衡、credit 用量与回调。
- `api/core/plugin/impl/model_runtime.py` 与 `model_runtime_factory.py` 从插件元数据构建 provider manager。
- `api/core/provider_manager.py` 管理 provider 生命周期。
- 供应商凭据/配置在 `api/services/model_provider/` 与 `api/models/provider.py`、`api/models/model.py` 中。

模型运行时的调用方向是 `AppRunner / Workflow Node → ModelManager → ProviderManager → plugin model runtime provider`。`ModelManager.for_tenant()` 把租户和用户作用域带入后续 provider 选择，插件工厂负责从插件元数据建立 provider manager，审核策略在同一边界绑定。

插件系统（`api/core/plugin/`）还包含 `endpoint`（插件 HTTP 数据面）、`entities`、`backwards_invocation`、`utils`；插件安装/升级由 `api/services/plugin/` 与 `api/tasks/plugin_autoupgrade*` 驱动，运行时与 `plugin-daemon` 通信。

## 4. Agent 编排

- `api/core/agent/`：Agent 策略与实体（工具调用循环、推理策略）。
- `api/core/app/apps/agent_chat/`、`agent_app/`：Agent 聊天/应用 runner。
- `api/core/workflow/nodes/agent_v2/`：工作流中的 Agent v2 节点，通过 `WorkflowAgentBindingResolver` 绑定 Agent 配置。
- `api/clients/agent_backend/`：与 `dify-agent-runtime`/`dify-agent` 后端通信的客户端（`request_builder`、`event_adapter`、`factory`、`errors`）。

## 5. 触发器

`api/core/workflow/nodes/trigger_*` 与 `api/controllers/trigger/`、`api/services/trigger/`、`api/models/trigger.py` 协作实现三类触发：webhook、schedule、plugin。`api/tasks/trigger_processing_tasks.py` 负责触发后的异步处理。

## 6. 可观测性

- `api/extensions/ext_otel.py`、`api/configs/observability/`：OpenTelemetry 装配。
- `api/core/telemetry/`、`api/services/tracing/`、`api/domain/tracing/`：追踪与遥测。
- Trace 后端以插件形式提供：`api/providers/trace/*`（Langfuse、LangSmith、Opik、Arize Phoenix、OTel、Aliyun、MLflow、Weave、Tencent）。
